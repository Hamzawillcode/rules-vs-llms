"""Project B: injector labels, rule detectors on each problem type, hybrid fail-safe."""
from __future__ import annotations

import pandas as pd
import pytest

from shared.config import PROJECT_B_DATA

POOL = PROJECT_B_DATA / "clean_pool.parquet"
pytestmark = pytest.mark.skipif(not POOL.exists(), reason="run python -m scripts.download_nyc311 and project_b.evaluate first")


@pytest.fixture(scope="module")
def setup():
    from project_b.corruption_injector.injector import build_context, to_ingest_schema
    from project_b.detectors.statistical.stats import fit_reference
    pool = pd.read_parquet(POOL).sample(n=60000, random_state=1).reset_index(drop=True)
    ref_rows, test_rows = pool.iloc[:40000], pool.iloc[40000:]
    raw_like = ref_rows.copy()
    raw_like.loc[raw_like.index[:500], "status"] = "Open"  # give the status classifier both classes
    ref = fit_reference(to_ingest_schema(ref_rows), raw_like)
    return test_rows, ref, build_context(ref_rows)


def test_injector_rates_and_labels(setup):
    from project_b.corruption_injector.injector import PROBLEMS, inject, sample_batch, BATCH_LEVEL
    test_rows, _, ctx = setup
    b = sample_batch(test_rows, 1000, 3)
    for p in PROBLEMS:
        out, lab = inject(b, p, 0.05, 11, ctx)
        if p in BATCH_LEVEL:
            assert lab.batch and not lab.rows.any()
        elif p in ("exact_duplicates", "near_duplicates"):
            assert len(out) == 1050 and lab.rows.sum() == 50
        elif p not in ("date_format_switch", "null_spike_agency"):
            assert lab.rows.sum() == 50, p


def test_rules_detect_their_problem_and_stay_quiet_on_clean(setup):
    from project_b.corruption_injector.injector import PROBLEMS, inject, sample_batch, BATCH_LEVEL
    from project_b.detectors.rules.rules import RULES
    test_rows, ref, ctx = setup
    clean = sample_batch(test_rows, 1000, 4)
    for p in ["renamed_or_dropped_column", "type_change", "date_format_switch", "lat_lon_swap", "exact_duplicates",
              "closed_before_created", "zip_borough_mismatch"]:
        out, lab = inject(clean, p, 0.05, 12, ctx)
        det = RULES[p](out, ref.rule_config())
        if p in BATCH_LEVEL:
            assert det.batch, p
        else:
            assert (det.rows & lab.rows).sum() == lab.rows.sum(), p
        assert not RULES[p](clean, ref.rule_config()).rows.any(), p
        assert det.alerts, p  # every detection explains itself


def test_hybrid_without_llm_fails_safe(setup):
    from project_b.hybrid.pipeline import mixed_batch, run
    test_rows, ref, ctx = setup
    batch, labels = mixed_batch(test_rows, ctx, size=1000)
    res = run(batch, ref, llm=None)
    for p in ("lat_lon_swap", "closed_before_created", "zip_borough_mismatch", "pii_in_text"):
        assert (res.detections[p].rows & labels[p]).sum() == labels[p].sum(), p
    # LLM stage unavailable -> candidates flagged UNCONFIRMED, never silently dropped
    assert res.unconfirmed.any()
    assert any("UNCONFIRMED" in a for a in res.detections["resolution_status_contradiction"].alerts)
