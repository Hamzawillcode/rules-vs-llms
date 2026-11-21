"""Task A4 — measure every implementation. Writes results/project_a_metrics.json.

    python -m project_a.evaluate --part rules compiled          # offline, full suites
    python -m project_a.evaluate --part llm parser              # live (budgeted) or replayed from cache
    LLM_MODE=replay python -m project_a.evaluate --part all     # reproduce from recorded responses, no quota

Measured per implementation:
  accuracy      total_tax exact (both regimes) and every-field exact, vs the suite's expected values
  determinism   identical output over 10 runs of the same input
  latency       per two-regime calculation (rules/compiled: timed over the whole suite; LLM: per call)
  cost          tokens -> cost per 1,000 requests at the reference list price (labelled estimate)
  traceability  share of non-zero output amounts that carry a legal clause
LLM sample sizes are fixed by the free-tier budget (see shared/config.py) and reported as such.
"""
from __future__ import annotations

import argparse
import json
import logging
import statistics
import sys
import time
from pathlib import Path
from typing import Any

from project_a.models import COMPARABLE_FIELDS, ComparisonResult, TaxInput
from shared.benchmarking import LatencyStats, repeat_for_determinism
from shared.config import RESULTS_DIR

log = logging.getLogger(__name__)
DATA = Path(__file__).parent / "data"
OUT = RESULTS_DIR / "project_a_metrics.json"

# Budgeted LLM samples (ids in the suites). Chosen to cover the risky provisions.
LLM_SAMPLE = {
    "2024-25": ["2024-25:G1_basic_12L", "2024-25:G3_new_87A_marginal_relief", "2024-25:G4_old_all_deductions",
                "2024-25:G5_surcharge_marginal_relief_50L", "2024-25:G6_super_senior_old"],
    "2025-26": ["2025-26:87A_new_1210000", "2025-26:surcharge_5000000_+10000"],
}
DETERMINISM_CASE = "2024-25:G3_new_87A_marginal_relief"


def load_suite(fy: str) -> list[dict[str, Any]]:
    return json.loads((DATA / f"test_cases_fy{fy.replace('-', '_')}.json").read_text())["cases"]


def score(res: ComparisonResult, case: dict[str, Any]) -> dict[str, Any]:
    tax_ok = all(getattr(res, r).total_tax == e["total_tax"] for r, e in case["expected"].items())
    mism = [f"{r}.{f}" for r, e in case["expected"].items() for f, v in e.items() if getattr(res, r).comparable()[f] != v]
    return {"total_tax_exact": tax_ok, "all_fields_exact": not mism, "mismatches": mism}


def traceability(res: ComparisonResult) -> float:
    """Share of non-zero comparable amounts for which the implementation names a clause."""
    total = traced = 0
    for reg in (res.old, res.new):
        clauses = {s.key: s.clause for s in reg.steps if s.clause}
        for f in COMPARABLE_FIELDS:
            if getattr(reg, f):
                total += 1
                traced += bool(clauses.get(f))
    return traced / total if total else 1.0


def eval_offline(name: str, engine, fy: str) -> dict[str, Any]:
    cases = load_suite(fy)
    inputs = [TaxInput.from_dict(c["input"]) for c in cases]
    t0 = time.perf_counter()
    results = [engine.calculate(i) for i in inputs]
    elapsed = time.perf_counter() - t0
    scores = [score(r, c) for r, c in zip(results, cases)]
    det = [repeat_for_determinism(lambda i=i: engine.calculate(i).comparable(), 10) for i in inputs[:20]]
    by_cat: dict[str, list[bool]] = {}
    for c, s in zip(cases, scores):
        by_cat.setdefault(c["category"], []).append(s["total_tax_exact"])
    return {
        "implementation": name, "fy": fy, "n_cases": len(cases),
        "total_tax_exact": sum(s["total_tax_exact"] for s in scores),
        "all_fields_exact": sum(s["all_fields_exact"] for s in scores),
        "failures": [{"id": c["id"], "mismatches": s["mismatches"]} for c, s in zip(cases, scores) if s["mismatches"]][:20],
        "by_category": {k: f"{sum(v)}/{len(v)}" for k, v in by_cat.items()},
        "deterministic_10x": f"{sum(d.deterministic for d in det)}/{len(det)} inputs",
        "latency_us_per_request": elapsed / len(cases) * 1e6,
        "llm_calls_per_request": 0, "cost_per_1000_usd": 0.0,
        "traceability": statistics.fmean(traceability(r) for r in results),
    }


def eval_llm(fy_list: tuple[str, ...] = ("2024-25", "2025-26")) -> dict[str, Any]:
    from project_a.llm_engine import LLMEngineError, LLMQueryEngine
    out: dict[str, Any] = {"implementation": "llm_query_time", "per_fy": {}}
    calls: list[dict[str, Any]] = []
    for fy in fy_list:
        engine = LLMQueryEngine(fy=fy)
        suite = {c["id"]: c for c in load_suite(fy)}
        rows = []
        for cid in LLM_SAMPLE[fy]:
            case = suite[cid]
            try:
                res = engine.calculate(TaxInput.from_dict(case["input"]))
                s = score(res, case)
                rows.append({"id": cid, **s, "consistency_issues": res.meta["consistency_issues"],
                             "traceability": traceability(res), "got_total": {"old": res.old.total_tax, "new": res.new.total_tax},
                             "expected_total": {r: e["total_tax"] for r, e in case["expected"].items()}})
                calls.append(res.meta)
            except LLMEngineError as exc:
                rows.append({"id": cid, "error": str(exc)[:200]})
        out["per_fy"][fy] = {"model": engine.client.model, "n": len(rows),
                             "total_tax_exact": sum(r.get("total_tax_exact", False) for r in rows),
                             "errors": sum("error" in r for r in rows), "cases": rows}
    # determinism: same input 10 times (distinct cache tags so each is a real call when recorded)
    engine = LLMQueryEngine(fy="2024-25")
    case = {c["id"]: c for c in load_suite("2024-25")}[DETERMINISM_CASE]
    inp = TaxInput.from_dict(case["input"])
    runs, outputs = [], []
    for i in range(10):
        try:
            res = engine.calculate(inp, cache_tag=f"determinism-{i}")
            outputs.append(json.dumps(res.comparable(), sort_keys=True))
            runs.append({"total_tax": {"old": res.old.total_tax, "new": res.new.total_tax}, **score(res, case)})
            calls.append(res.meta)
        except LLMEngineError as exc:
            outputs.append(f"error:{type(exc).__name__}")
            runs.append({"error": str(exc)[:200]})
    out["determinism"] = {"case": DETERMINISM_CASE, "runs": 10, "distinct_outputs": len(set(outputs)),
                          "correct_runs": sum(r.get("total_tax_exact", False) for r in runs), "detail": runs}
    lat = [c["latency_s"] for c in calls]
    out["calls_measured"] = len(calls)
    out["latency_s"] = LatencyStats.from_seconds(lat).as_dict() if lat else None
    if calls:
        ref = statistics.fmean(c["ref_cost_usd"] for c in calls)
        out["mean_tokens"] = {k: statistics.fmean(c[k] for c in calls) for k in ("input_tokens", "output_tokens", "thinking_tokens")}
        out["ref_cost_per_1000_usd"] = ref * 1000
        out["traceability_note"] = "clauses are model-written 'workings'; mapped to fields by step name only, not verified"
    return out


def eval_parser(batch_size: int = 10, singles: int = 3, negation_rule: bool = True) -> dict[str, Any]:
    from project_a.parser import NLParser, parse_batch
    cases = json.loads((DATA / "nl_descriptions.json").read_text())["cases"]
    parser = NLParser()
    results = []
    for i in range(0, len(cases), batch_size):
        chunk = cases[i:i + batch_size]
        try:
            results += list(zip(chunk, parse_batch(parser, [c["text"] for c in chunk], negation_rule)))
        except Exception as exc:  # noqa: BLE001
            results += [(c, exc) for c in chunk]
    single_lat = []
    for c in cases[:singles]:  # per-request latency of the production (one description per call) path
        try:
            single_lat.append(parser.parse(c["text"]).meta["latency_s"])
        except Exception as exc:  # noqa: BLE001
            log.warning("single parse failed: %s", exc)
    rows, n_ok = [], 0
    for c, r in results:
        exp = c["expected"]
        if isinstance(r, Exception):
            rows.append({"id": c["id"], "style": c["style"], "error": str(r)[:150]})
            continue
        row = {"id": c["id"], "style": c["style"], "expected_status": exp["status"], "status": r.status,
               "questions": r.questions, "warnings": r.warnings}
        if exp["status"] == "complete":
            fields_ok = r.complete and all(
                (getattr(r.tax_input, k).value if k == "age_category" else getattr(r.tax_input, k)) == v
                for k, v in exp["fields"].items())
            row["correct"] = fields_ok
            row["got"] = r.tax_input.to_dict() if r.tax_input else None
        else:
            asked = " ".join(r.questions).lower()
            row["correct"] = (not r.complete) and all(t.lower() in asked for t in exp["topics"])
            row["guessed_instead_of_asking"] = r.complete
        n_ok += row["correct"]
        rows.append(row)
    by_style: dict[str, list[bool]] = {}
    for row in rows:
        by_style.setdefault(row["style"], []).append(row.get("correct", False))
    should_ask = [r for r in rows if r.get("expected_status") == "needs_clarification"]
    return {"implementation": "parser", "n": len(cases), "correct": n_ok, "batch_size": batch_size,
            "status_accuracy": sum(r.get("status") == r.get("expected_status") for r in rows) / len(rows),
            "guessed_when_should_ask": sum(r.get("guessed_instead_of_asking", False) for r in should_ask),
            "asked_when_complete": sum(1 for r in rows if r.get("expected_status") == "complete" and r.get("status") != "complete"),
            "by_style": {k: f"{sum(v)}/{len(v)}" for k, v in by_style.items()},
            "single_call_latency_s": single_lat, "rows": rows}


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--part", nargs="+", default=["all"], choices=["all", "rules", "compiled", "llm", "parser"])
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    parts = {"rules", "compiled", "llm", "parser"} if "all" in args.part else set(args.part)
    report = json.loads(OUT.read_text()) if OUT.exists() else {}
    if "rules" in parts:
        from project_a.tax_engine import RuleEngine
        report["rules"] = {fy: eval_offline("rules", RuleEngine(fy), fy) for fy in ("2024-25", "2025-26")}
    if "compiled" in parts:
        from project_a.compiled_rules.runtime import CompiledRulesEngine, CompiledRulesError
        report["compiled_rules"] = {}
        for fy in ("2024-25", "2025-26"):
            try:
                report["compiled_rules"][fy] = eval_offline("compiled_rules", CompiledRulesEngine(fy), fy)
            except CompiledRulesError as exc:
                report["compiled_rules"][fy] = {"error": str(exc)}
    if "llm" in parts:
        report["llm_query_time"] = eval_llm()
    if "parser" in parts:
        report["parser_v1"] = {**eval_parser(negation_rule=False), "note": "v1: before error analysis (no negation rule)"}
        report["parser"] = eval_parser()
    # Merge into what is on disk NOW: another run may have written other parts meanwhile.
    written = {"rules": ["rules"], "compiled": ["compiled_rules"], "llm": ["llm_query_time"], "parser": ["parser", "parser_v1"]}
    latest = json.loads(OUT.read_text()) if OUT.exists() else {}
    for part in parts:
        for key in written[part]:
            latest[key] = report[key]
    report = latest
    OUT.write_text(json.dumps(report, indent=1, default=str))
    for k, v in report.items():
        if isinstance(v, dict) and "2024-25" in v:
            for fy, m in v.items():
                print(k, fy, {kk: m.get(kk) for kk in ("n_cases", "total_tax_exact", "all_fields_exact", "deterministic_10x",
                                                     "latency_us_per_request", "traceability", "error") if kk in m})
    if "llm_query_time" in report and "llm" in parts:
        m = report["llm_query_time"]
        print("llm", {fy: f"{d['total_tax_exact']}/{d['n']} (errors {d['errors']})" for fy, d in m["per_fy"].items()},
              "determinism distinct:", m["determinism"]["distinct_outputs"], "latency:", m["latency_s"])
    if "parser" in report and "parser" in parts:
        m = report["parser"]
        print("parser", m["correct"], "/", m["n"], "guessed_when_should_ask:", m["guessed_when_should_ask"], m["by_style"])
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
