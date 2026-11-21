"""Run one taxpayer through all available implementations and show the differences.

    python -m project_a.compare --case G4_old_all_deductions        # a golden case
    python -m project_a.compare --json '{"gross_salary": 1200000, "age_category": "below_60"}'
    python -m project_a.compare --text "Salary 18 lakh, rent 25k per month in Pune, age 30"
    python -m project_a.compare --case G1_basic_12L --only rules     # skip LLM-backed engines

The hand-coded rule engine is the reference column; other columns show their own
values with a mark where they differ. Nothing is adjusted to make columns agree.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from pathlib import Path
from typing import Any

from project_a.models import COMPARABLE_FIELDS, ComparisonResult, TaxCalculator, TaxInput
from project_a.tax_engine import RuleEngine
from project_a.tax_engine.engine import inr

log = logging.getLogger(__name__)
GOLDEN = Path(__file__).parent / "data" / "golden_cases.json"
IMPLEMENTATIONS = ("rules", "llm_query_time", "compiled_rules")


def build_engines(names: tuple[str, ...] = IMPLEMENTATIONS, fy: str = "2024-25") -> tuple[dict[str, TaxCalculator], dict[str, str]]:
    """Instantiate what is available. Returns (engines, reasons_unavailable)."""
    engines: dict[str, TaxCalculator] = {}
    unavailable: dict[str, str] = {}
    for name in names:
        try:
            if name == "rules":
                engines[name] = RuleEngine(fy)
            elif name == "llm_query_time":
                from project_a.llm_engine import LLMQueryEngine
                engines[name] = LLMQueryEngine(fy=fy)
            elif name == "compiled_rules":
                from project_a.compiled_rules.runtime import CompiledRulesEngine
                engines[name] = CompiledRulesEngine(fy)
        except Exception as exc:  # noqa: BLE001 — report why, keep going with the others
            unavailable[name] = f"{type(exc).__name__}: {exc}"
    return engines, unavailable


def run_all(inp: TaxInput, engines: dict[str, TaxCalculator]) -> dict[str, ComparisonResult | str]:
    out: dict[str, ComparisonResult | str] = {}
    for name, eng in engines.items():
        try:
            out[name] = eng.calculate(inp)
        except Exception as exc:  # noqa: BLE001 — a failure is a result to show, not to hide
            out[name] = f"ERROR {type(exc).__name__}: {exc}"
    return out


def diff_table(results: dict[str, ComparisonResult | str]) -> str:
    names = list(results)
    ok = {n: r for n, r in results.items() if isinstance(r, ComparisonResult)}
    ref = ok.get("rules")
    width = 16
    lines = [f"{'field':<26}" + "".join(f"{n:>{width}}" for n in names)]
    for regime in ("old", "new"):
        lines.append(f"-- {regime} regime")
        for f in COMPARABLE_FIELDS:
            row = f"{f:<26}"
            for n in names:
                r = results[n]
                if not isinstance(r, ComparisonResult):
                    row += f"{'(error)':>{width}}"
                    continue
                v = getattr(r, regime).comparable()[f]
                mark = " *" if ref is not None and n != "rules" and v != getattr(ref, regime).comparable()[f] else "  "
                row += f"{inr(v) + mark:>{width}}"
            lines.append(row)
    lines.append(f"{'recommended':<26}" + "".join(
        f"{(r.recommended if isinstance(r, ComparisonResult) else '-'):>{width}}" for r in results.values()))
    lines.append("(* = differs from the hand-coded rule engine)")
    for n, r in results.items():
        if isinstance(r, str):
            lines.append(f"{n}: {r}")
        elif r.meta.get("consistency_issues"):
            lines.append(f"{n} internal inconsistencies: {r.meta['consistency_issues']}")
        if isinstance(r, ComparisonResult) and "latency_s" in r.meta:
            lines.append(f"{n}: latency {r.meta['latency_s']:.2f}s, tokens in/out/thinking "
                         f"{r.meta['input_tokens']}/{r.meta['output_tokens']}/{r.meta['thinking_tokens']}")
    return "\n".join(lines)


def golden_input(case_id: str) -> TaxInput:
    cases = {c["id"]: c for c in json.loads(GOLDEN.read_text())["cases"]}
    if case_id not in cases:
        raise SystemExit(f"unknown case {case_id}; choose from {sorted(cases)}")
    return TaxInput.from_dict(cases[case_id]["input"])


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    src = p.add_mutually_exclusive_group(required=True)
    src.add_argument("--case")
    src.add_argument("--json")
    src.add_argument("--text")
    p.add_argument("--only", nargs="+", choices=IMPLEMENTATIONS, default=list(IMPLEMENTATIONS))
    p.add_argument("--explain", action="store_true", help="print the rule engine's clause-by-clause breakdown")
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)

    if args.case:
        inp = golden_input(args.case)
    elif args.json:
        inp = TaxInput.from_dict(json.loads(args.json))
    else:
        from project_a.parser import NLParser
        parsed = NLParser().parse(args.text)
        for a in parsed.assumptions:
            print(f"assumption: {a}")
        for w in parsed.warnings:
            print(f"warning: {w}")
        if not parsed.complete:
            print("Need more information before calculating:")
            for q in parsed.questions:
                print(f"  ? {q}")
            return 2
        inp = parsed.tax_input
    print(f"input: {json.dumps(inp.to_dict())}")

    engines, unavailable = build_engines(tuple(args.only))
    for n, why in unavailable.items():
        print(f"[{n} unavailable: {why}]")
    results = run_all(inp, engines)
    print(diff_table(results))
    if args.explain and isinstance(results.get("rules"), ComparisonResult):
        from project_a.tax_engine import format_breakdown
        print(format_breakdown(results["rules"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
