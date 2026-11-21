"""Task B3/B4 — run every detector family on every problem type and measure it.

    python -m project_b.evaluate                      # rules + stats on full batches, LLM on samples (cached)
    LLM_MODE=replay python -m project_b.evaluate      # reproduce without any API call

Design (all seeded):
  reference : 300k clean rows (fit stats + rule config) - never used in test batches
  test      : per problem type, K=3 corrupted batches of 2,000 rows at 5% (batch-level types: whole batch)
  clean     : 3 clean batches of 2,000 rows -> false-alarm rate
  LLM       : budget-limited - one 30-row sample per problem type (10 corrupted + 20 clean rows when the
              problem is row-level) + 2 clean 30-row samples; detection measured on the sampled rows.
Writes results/project_b_metrics.json.
"""
from __future__ import annotations

import json
import logging
import statistics
import sys
import time
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from project_b.corruption_injector.injector import (
    BATCH_LEVEL, LETTER, PROBLEMS, build_context, clean_pool, inject, to_ingest_schema,
)
from project_b.detectors.base import Detection
from project_b.detectors.rules.rules import RULES
from project_b.detectors.statistical.stats import STATS, Reference, fit_reference
from project_b.reference import load_raw
from shared.config import PROJECT_B_DATA, RANDOM_SEED, RESULTS_DIR

log = logging.getLogger(__name__)
OUT = RESULTS_DIR / "project_b_metrics.json"
BATCH, RATE, K, N_CLEAN, LLM_SAMPLE = 2000, 0.05, 3, 3, 30


def prepare() -> tuple[pd.DataFrame, pd.DataFrame, Reference, dict[str, Any]]:
    pool_path = PROJECT_B_DATA / "clean_pool.parquet"
    raw = load_raw()
    pool = pd.read_parquet(pool_path) if pool_path.exists() else clean_pool(raw)
    pool = pool.sample(frac=1.0, random_state=RANDOM_SEED).reset_index(drop=True)
    ref_rows, test_rows = pool.iloc[:300_000], pool.iloc[300_000:]
    raw_sample = raw.sample(n=300_000, random_state=RANDOM_SEED)
    t0 = time.perf_counter()
    ref = fit_reference(to_ingest_schema(ref_rows), raw_sample, raw["resolution_description"])
    log.info("reference fitted in %.1fs", time.perf_counter() - t0)
    return test_rows, ref_rows, ref, build_context(ref_rows)


def batches(test_rows: pd.DataFrame, ctx: dict[str, Any]):
    clean = [to_ingest_schema(test_rows.sample(n=BATCH, random_state=1000 + i)) for i in range(N_CLEAN)]
    corrupted = {}
    for pi, p in enumerate(PROBLEMS):
        corrupted[p] = []
        for k in range(K):
            base = to_ingest_schema(test_rows.sample(n=BATCH, random_state=2000 + 10 * pi + k))
            corrupted[p].append(inject(base, p, RATE, seed=3000 + 10 * pi + k, ctx=ctx))
    return clean, corrupted


def run_detector(fn, batch, arg) -> tuple[Detection, float]:
    t0 = time.perf_counter()
    try:
        det = fn(batch, arg)
    except Exception as exc:  # noqa: BLE001 — a crash on bad input is itself a finding
        det = Detection.empty(batch)
        det.alerts.append(f"DETECTOR CRASHED: {type(exc).__name__}: {exc}")
        det.meta["crashed"] = True
    return det, time.perf_counter() - t0


def score_family(name: str, fns: dict, arg, clean, corrupted) -> dict[str, Any]:
    out = {}
    for p in PROBLEMS:
        fn = fns[p]
        tp = fn_ = fp = tn = 0
        b_hit = b_fa = 0
        secs, rows_timed, alerts, crashes = 0.0, 0, [], 0
        for batch, lab in corrupted[p]:
            det, s = run_detector(fn, batch, arg)
            secs += s; rows_timed += len(batch); crashes += det.meta.get("crashed", False)
            b_hit += det.batch or bool(det.rows.any())
            if p not in BATCH_LEVEL:
                tp += int((det.rows & lab.rows).sum()); fn_ += int((~det.rows & lab.rows).sum())
            alerts += det.alerts[:2]
        for batch in clean:
            det, s = run_detector(fn, batch, arg)
            secs += s; rows_timed += len(batch)
            fp += int(det.rows.sum()); tn += int((~det.rows).sum())
            b_fa += det.batch or bool(det.rows.any())
        res = {
            "level": "batch" if p in BATCH_LEVEL else "row",
            "detection_rate": (b_hit / K) if p in BATCH_LEVEL else (tp / max(1, tp + fn_)),
            "false_alarm_rate": (b_fa / N_CLEAN) if p in BATCH_LEVEL else (fp / max(1, fp + tn)),
            "clean_batches_with_any_alert": f"{b_fa}/{N_CLEAN}",
            "throughput_rows_per_s": rows_timed / secs if secs else None,
            "cost_per_million_rows_usd": 0.0, "crashes": crashes, "example_alerts": alerts[:3],
        }
        out[p] = res
        log.info("%-6s %-34s det=%.2f fa=%.4f", name, p, res["detection_rate"], res["false_alarm_rate"])
    return out


def llm_samples(batch: pd.DataFrame, lab, problem: str, rng: np.random.Generator) -> list[int]:
    if problem in BATCH_LEVEL:
        return sorted(rng.choice(batch.index, size=LLM_SAMPLE, replace=False).tolist())
    bad = batch.index[lab.rows.to_numpy()]
    good = batch.index[~lab.rows.to_numpy()]
    if problem in ("exact_duplicates", "near_duplicates"):  # include each duplicate's original so it is detectable
        n_bad = 8
        picked_bad = rng.choice(bad, size=n_bad, replace=False)
        originals = [int(i) - BATCH for i in picked_bad if int(i) >= BATCH]  # copies were appended after the originals
        originals = [o for o in originals if o in batch.index] if problem == "exact_duplicates" else []
        rest = rng.choice(good.difference(originals), size=LLM_SAMPLE - n_bad - len(originals), replace=False)
        return sorted([*map(int, picked_bad), *originals, *map(int, rest)])
    picked = [*rng.choice(bad, size=min(10, len(bad)), replace=False), *rng.choice(good, size=LLM_SAMPLE - min(10, len(bad)), replace=False)]
    return sorted(int(i) for i in picked)


def score_llm(clean, corrupted) -> dict[str, Any]:
    from project_b.detectors.llm.llm_review import LLMReviewer
    from shared.config import LLM_MODELS
    from shared.gemini_client import GeminiCallFailed, GeminiError
    reviewer = LLMReviewer(model=LLM_MODELS["dq_review_eval"])
    rng = np.random.default_rng(RANDOM_SEED)
    out, usage = {}, []
    clean_dets = []
    for i, batch in enumerate(clean[:2]):
        idx = sorted(rng.choice(batch.index, size=LLM_SAMPLE, replace=False).tolist())
        try:
            dets, meta = reviewer.review(batch, idx, tag=f"clean-{i}")
            usage.append(meta)
            clean_dets.append((dets, idx))
        except GeminiCallFailed as exc:  # non-retryable (e.g. 400): every further call would fail the same way
            log.error("LLM review failed non-retryably, aborting LLM evaluation: %s", exc)
            return {"_aborted": str(exc)[:300]}
        except GeminiError as exc:
            log.warning("LLM clean review failed: %s", exc)
    for p in PROBLEMS:
        batch, lab = corrupted[p][0]
        idx = llm_samples(batch, lab, p, rng)
        try:
            dets, meta = reviewer.review(batch, idx, tag=f"{p}-0")
        except GeminiCallFailed as exc:
            out[p] = {"error": f"{type(exc).__name__}: {str(exc)[:160]}"}
            if "non-retryable" in str(exc):  # a 4xx bug: every further call would fail the same way
                log.error("aborting remaining LLM reviews after non-retryable error")
                break
            continue  # overload (503) after retries: skip this type, keep going
        except GeminiError as exc:
            out[p] = {"error": f"{type(exc).__name__}: {str(exc)[:160]}"}
            continue
        usage.append(meta)
        det = dets[p]
        sel = pd.Series(batch.index.isin(idx), index=batch.index)
        if p in BATCH_LEVEL:
            detected = det.batch or bool(det.rows.any())
            res = {"level": "batch", "detection_rate": float(detected)}
        else:
            bad = lab.rows & sel
            res = {"level": "row", "bad_rows_in_sample": int(bad.sum()),
                   "detection_rate": int((det.rows & bad).sum()) / max(1, int(bad.sum())),
                   "other_types_flagged_on_clean_rows_in_sample": int(sum(
                       (d.rows & sel & ~lab.rows).sum() for q, d in dets.items() if q != p))}
        fa_rows = sum(int(cd[p].rows.sum()) for cd, _ in clean_dets)
        fa_batches = sum(bool(cd[p].batch) for cd, _ in clean_dets)
        res["false_alarm_rate"] = (fa_batches / max(1, len(clean_dets))) if p in BATCH_LEVEL else fa_rows / max(1, LLM_SAMPLE * len(clean_dets))
        res["example_alerts"] = det.alerts[:3]
        out[p] = res
        log.info("llm    %-34s det=%.2f fa=%.4f", p, res["detection_rate"], res["false_alarm_rate"])
    if usage:
        rows = sum(u["rows_reviewed"] for u in usage)
        cost = sum(u["ref_cost_usd"] for u in usage)
        secs = sum(u["latency_s"] for u in usage)
        summary = {"calls": len(usage), "rows_reviewed": rows, "model": usage[0]["model"],
                   "mean_latency_s": statistics.fmean(u["latency_s"] for u in usage),
                   "tokens_per_row": sum(u["input_tokens"] + u["output_tokens"] + u["thinking_tokens"] for u in usage) / rows,
                   "ref_cost_per_million_rows_usd": cost / rows * 1e6, "throughput_rows_per_s": rows / secs,
                   "clean_sample_any_alerts": [sum(int(d.rows.sum()) for d in cd.values()) for cd, _ in clean_dets]}
        for p in out:
            if "error" not in out[p]:
                out[p]["cost_per_million_rows_usd"] = summary["ref_cost_per_million_rows_usd"]
                out[p]["throughput_rows_per_s"] = summary["throughput_rows_per_s"]
        out["_summary"] = summary
    return out


def main(argv: list[str] | None = None) -> int:
    import argparse
    ap = argparse.ArgumentParser()
    ap.add_argument("--skip-llm", action="store_true")
    args = ap.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    for noisy in ("httpx", "google_genai", "google_genai.models"):
        logging.getLogger(noisy).setLevel(logging.WARNING)
    test_rows, ref_rows, ref, ctx = prepare()
    clean, corrupted = batches(test_rows, ctx)
    report = json.loads(OUT.read_text()) if OUT.exists() else {}
    report["config"] = {"batch_size": BATCH, "rate": RATE, "corrupted_batches_per_type": K, "clean_batches": N_CLEAN,
                        "llm_sample_rows": LLM_SAMPLE, "reference_rows": len(ref_rows), "seed": RANDOM_SEED}
    report["rules"] = score_family("rules", RULES, ref.rule_config(), clean, corrupted)
    report["stats"] = score_family("stats", STATS, ref, clean, corrupted)
    from project_b.detectors.statistical.stats import s_lat_lon_isolation_forest
    report["stats_alternatives"] = {"lat_lon_swap_isolation_forest": score_family(
        "iforest", {p: s_lat_lon_isolation_forest for p in PROBLEMS}, ref, clean,
        {p: corrupted[p] if p == "lat_lon_swap" else [] for p in PROBLEMS})["lat_lon_swap"]}
    if not args.skip_llm:
        report["llm"] = score_llm(clean, corrupted)
    OUT.write_text(json.dumps(report, indent=1, default=str))
    print(f"\n{'problem':<34}{'rules det/fa':>18}{'stats det/fa':>18}{'llm det/fa':>18}")
    for p in PROBLEMS:
        cells = []
        for fam in ("rules", "stats", "llm"):
            m = report.get(fam, {}).get(p, {})
            cells.append("-" if not m or "error" in m else f"{m['detection_rate']:.2f}/{m['false_alarm_rate']:.4f}")
        print(f"{LETTER[p]}) {p:<31}" + "".join(f"{c:>18}" for c in cells))
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
