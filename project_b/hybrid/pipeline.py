"""Task B5 — the hybrid data-quality pipeline: each check uses the family that won its measurement.

  Stage 1  RULES on every row       cheap, deterministic, exact explanations
  Stage 2  STATISTICS per batch     learned baselines where fixed thresholds misfire
  Stage 3  LLM on candidates only   semantic confirmation where rules/stats are weakest
                                    (resolution text vs status), on rows stage 2 already flagged

If the LLM is unavailable or over budget, stage-3 candidates stay flagged as UNCONFIRMED (fail safe:
a CFO should see 'needs review', never a silently dropped alert).

    python -m project_b.hybrid.pipeline          # end-to-end on a mixed batch, writes results/project_b_hybrid.json
"""
from __future__ import annotations

import json
import logging
import sys
import time
from dataclasses import dataclass, field
from typing import Any

import numpy as np
import pandas as pd

from project_b.corruption_injector.injector import BATCH_LEVEL, PROBLEMS, inject, to_ingest_schema
from project_b.detectors.base import Detection
from project_b.detectors.rules import rules as R
from project_b.detectors.statistical import stats as S
from shared.config import RANDOM_SEED, RESULTS_DIR

log = logging.getLogger(__name__)
OUT = RESULTS_DIR / "project_b_hybrid.json"

# Which family owns each check (justified in DECISION_MATRIX.md by results/project_b_metrics.json)
PLAN = {
    "renamed_or_dropped_column": ("rule", R.r_schema), "type_change": ("rule", R.r_types),
    "date_format_switch": ("rule", R.r_date_format), "lat_lon_swap": ("rule", R.r_lat_lon),
    "exact_duplicates": ("rule", R.r_exact_dup), "near_duplicates": ("rule", R.r_near_dup),
    "closed_before_created": ("rule", R.r_closed_before_created), "zip_borough_mismatch": ("rule", R.r_zip_borough),
    "null_spike_agency": ("stat", S.s_null_spike), "complaint_descriptor_mismatch": ("stat", S.s_complaint_descriptor),
    "pii_in_text": ("rule+stat", None), "resolution_status_contradiction": ("stat->llm", None),
}
LLM_CHUNK = 30


@dataclass
class PipelineResult:
    detections: dict[str, Detection]
    unconfirmed: pd.Series
    timings_s: dict[str, float] = field(default_factory=dict)
    llm: dict[str, Any] = field(default_factory=dict)


def _candidates_status(batch: pd.DataFrame, ref) -> pd.Series:
    """High-recall candidate net for resolution/status contradictions: keyword rule OR classifier at a loose threshold."""
    rule = R.r_resolution_status(batch, ref.rule_config()).rows
    text = batch.get("resolution_description", pd.Series("", index=batch.index)).fillna("").astype(str)
    has = text.str.len() > 0
    loose = pd.Series(False, index=batch.index)
    if has.any() and "status" in batch.columns:
        p_closed = ref.status_clf.predict_proba(ref.status_vec.transform(text[has]))[:, 1]
        p_actual = np.where(batch.loc[has, "status"].eq("Closed"), p_closed, 1 - p_closed)
        loose.loc[has] = p_actual < 0.30
    return rule | loose


def run(batch: pd.DataFrame, ref, llm=None, tag: str = "") -> PipelineResult:
    dets: dict[str, Detection] = {}
    t: dict[str, float] = {}
    cfg = ref.rule_config()

    t0 = time.perf_counter()
    for p, (fam, fn) in PLAN.items():
        if fam == "rule":
            dets[p] = fn(batch, cfg)
    pii = R.r_pii(batch, cfg)  # phone/email regex with institutional allowlist
    t["stage1_rules"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    for p, (fam, fn) in PLAN.items():
        if fam == "stat":
            dets[p] = fn(batch, ref)
    names = S.s_pii(batch, ref)  # out-of-vocabulary name-like pairs
    pii.rows = pii.rows | names.rows
    pii.alerts += names.alerts
    dets["pii_in_text"] = pii
    cand = _candidates_status(batch, ref)
    t["stage2_stats"] = time.perf_counter() - t0

    t0 = time.perf_counter()
    status_det = Detection.empty(batch)
    unconfirmed = pd.Series(False, index=batch.index)
    calls, reviewed, usage = 0, 0, []
    idx = list(batch.index[cand])
    chunk_size = 40 if isinstance(llm, tuple) else LLM_CHUNK
    for i in range(0, len(idx), chunk_size):
        chunk = idx[i:i + chunk_size]
        if llm is None:
            unconfirmed.loc[chunk] = True
            continue
        try:
            if isinstance(llm, tuple) and llm[0] == "targeted":
                from project_b.detectors.llm.llm_review import confirm_status_contradictions
                flags, alerts, meta = confirm_status_contradictions(llm[1], batch, chunk, tag=f"hybrid-targeted-{tag}-{i}")
            else:
                out, meta = llm.review(batch, chunk, tag=f"hybrid-{tag}-{i}")
                flags, alerts = out["resolution_status_contradiction"].rows, out["resolution_status_contradiction"].alerts
            calls += 1
            reviewed += len(chunk)
            usage.append(meta)
            status_det.rows |= flags
            status_det.alerts += alerts[:3]
        except Exception as exc:  # noqa: BLE001 — budget/outage: fail safe, keep as unconfirmed
            log.warning("LLM stage unavailable (%s); %d candidates left UNCONFIRMED", type(exc).__name__, len(chunk))
            unconfirmed.loc[chunk] = True
    if unconfirmed.any():
        status_det.add_rows(unconfirmed, "UNCONFIRMED candidate: status/resolution may contradict (LLM confirmation unavailable)")
    dets["resolution_status_contradiction"] = status_det
    t["stage3_llm"] = time.perf_counter() - t0
    llm_info = {"calls": calls, "rows_sent_to_llm": reviewed, "candidates": int(cand.sum())}
    if usage:
        llm_info.update(model=usage[0]["model"], latency_s=sum(u["latency_s"] for u in usage),
                        tokens=sum(u["input_tokens"] + u["output_tokens"] + u["thinking_tokens"] for u in usage),
                        ref_cost_usd=sum(u["ref_cost_usd"] for u in usage))
    return PipelineResult(dets, unconfirmed, t, llm_info)


def mixed_batch(test_rows: pd.DataFrame, ctx, size: int = 2000, seed: int = 77) -> tuple[pd.DataFrame, dict[str, pd.Series]]:
    """One batch with several ROW-level problems at 1% each (disjoint rows), as production data would look."""
    base = to_ingest_schema(test_rows.sample(n=size, random_state=seed))
    labels: dict[str, pd.Series] = {}
    row_types = ["lat_lon_swap", "closed_before_created", "zip_borough_mismatch", "complaint_descriptor_mismatch",
                 "resolution_status_contradiction", "pii_in_text"]
    rng = np.random.default_rng(seed)
    order = rng.permutation(size)
    per = size // 100  # 1%
    for k, p in enumerate(row_types):
        rows = base.index[order[k * per:(k + 1) * per]]
        part, lab = inject(base.loc[rows].copy(), p, 1.0, seed + k, ctx)
        base.loc[rows] = part.loc[rows].to_numpy()
        labels[p] = pd.Series(base.index.isin(rows), index=base.index)
    return base, labels


def main() -> int:
    from project_b.detectors.llm.llm_review import LLMReviewer
    from project_b.evaluate import prepare
    from shared.config import LLM_MODELS
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    for noisy in ("httpx", "google_genai", "google_genai.models"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    test_rows, _, ref, ctx = prepare()
    batch, labels = mixed_batch(test_rows, ctx)
    clean = to_ingest_schema(test_rows.sample(n=2000, random_state=4242))
    llm = LLMReviewer(model=LLM_MODELS["dq_review"])  # the 3.5-flash-lite calls left after the 400 incident

    from shared.gemini_client import GeminiClient
    variants = {"v1_generic_review": llm,
                "v2_targeted_confirmation": ("targeted", GeminiClient(model=LLM_MODELS["dq_review_backup"], purpose="project_b"))}
    res_clean = run(clean, ref, None, tag="clean")  # clean batch with stage 3 OFF = worst-case false alarms
    clean_fa = {p: int(d.rows.sum()) for p, d in res_clean.detections.items()}
    report = {"batch_rows": len(batch), "mix": "6 row-level problem types at 1% each (disjoint rows)",
              "clean_batch_flags_per_check_stage3_off": clean_fa, "variants": {}}
    for name, client in variants.items():
        t0 = time.perf_counter()
        res = run(batch, ref, client, tag="mixed")
        wall = time.perf_counter() - t0
        per_type = {}
        for p, lab in labels.items():
            det = res.detections[p]
            per_type[p] = {"detection_rate": round(int((det.rows & lab).sum()) / int(lab.sum()), 3),
                           "false_alarms_in_mixed_batch": int((det.rows & ~lab).sum()),
                           "unconfirmed": int(res.unconfirmed.sum()) if p == "resolution_status_contradiction" else 0,
                           "owner": PLAN[p][0], "example_alerts": det.alerts[:2]}
        rps = len(batch) / (res.timings_s["stage1_rules"] + res.timings_s["stage2_stats"])
        report["variants"][name] = {"per_type": per_type, "timings_s": res.timings_s, "wall_s": wall, "llm": res.llm,
                                    "rows_per_s_rules_and_stats": rps,
                                    "share_of_rows_sent_to_llm": res.llm["rows_sent_to_llm"] / len(batch)}
        print(f"== {name}")
        for p, m in per_type.items():
            print(f"  {p:34} {m['owner']:10} det={m['detection_rate']:.2f} fa={m['false_alarms_in_mixed_batch']} unconfirmed={m['unconfirmed']}")
        print("  LLM:", res.llm, "| rows/s stages 1-2:", round(rps))
    # stage-2 candidate net alone (no LLM) for comparison
    res_nollm = run(batch, ref, None, tag="mixed")
    lab = labels["resolution_status_contradiction"]
    d = res_nollm.detections["resolution_status_contradiction"]
    report["stage2_only_status"] = {"detection_rate": round(int((d.rows & lab).sum()) / int(lab.sum()), 3),
                                    "false_alarms_in_mixed_batch": int((d.rows & ~lab).sum())}
    print("stage-2 candidates only (no LLM):", report["stage2_only_status"])
    OUT.write_text(json.dumps(report, indent=1, default=str))
    for p, m in per_type.items():
        print(f"{p:34} {m['owner']:10} det={m['detection_rate']:.2f} fa={m['false_alarms_in_mixed_batch']} unconfirmed={m['unconfirmed']}")
    print("LLM:", res.llm, "| rows/s stages 1-2:", round(rows_per_s_stage12), "| clean-batch flags:", clean_fa)
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
