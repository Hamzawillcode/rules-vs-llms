"""Phase 2 smoke check: run every implementation on the hand-worked golden cases.

    python -m project_a.smoke_golden [--only rules compiled_rules]

Writes results/phase2_golden_smoke.json with every value, every mismatch and LLM usage.
This is a small sanity run (8 cases); the full measurement suite is Phase 3.
"""
from __future__ import annotations

import argparse
import json
import logging
import sys
from datetime import datetime, timezone

from project_a.compare import GOLDEN, IMPLEMENTATIONS, build_engines
from project_a.models import ComparisonResult, TaxInput
from shared.config import RESULTS_DIR

OUT = RESULTS_DIR / "phase2_golden_smoke.json"


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--only", nargs="+", choices=IMPLEMENTATIONS, default=list(IMPLEMENTATIONS))
    args = p.parse_args(argv)
    logging.basicConfig(level=logging.WARNING)
    cases = json.loads(GOLDEN.read_text())["cases"]
    engines, unavailable = build_engines(tuple(args.only))
    # Merge into the existing file: a partial run (e.g. --only rules) must never erase
    # another implementation's results (that bug once overwrote the live LLM run).
    report: dict = json.loads(OUT.read_text()) if OUT.exists() else {}
    report.setdefault("implementations", {})
    report["unavailable"] = unavailable
    run_at = datetime.now(timezone.utc).isoformat(timespec="seconds")

    for name, eng in engines.items():
        rows, exact = [], 0
        for case in cases:
            row: dict = {"id": case["id"]}
            try:
                res: ComparisonResult = eng.calculate(TaxInput.from_dict(case["input"]))
            except Exception as exc:  # noqa: BLE001 — failures are results
                row["error"] = f"{type(exc).__name__}: {exc}"
                rows.append(row)
                continue
            row["mismatches"] = [
                {"regime": reg, "field": f, "expected": v, "got": getattr(res, reg).comparable()[f]}
                for reg, exp in case["expected"].items() for f, v in exp.items()
                if getattr(res, reg).comparable()[f] != v]
            row["total_tax_exact"] = all(getattr(res, reg).total_tax == exp["total_tax"]
                                         for reg, exp in case["expected"].items() if "total_tax" in exp)
            exact += row["total_tax_exact"]
            row["got"] = res.comparable()
            row["meta"] = {k: v for k, v in res.meta.items() if k != "raw"}
            rows.append(row)
        report["implementations"][name] = {"run_at_utc": run_at, "cases": rows, "total_tax_exact": exact, "n": len(cases)}
        print(f"{name:<16} total_tax exact on {exact}/{len(cases)} golden cases")
        for r in rows:
            if r.get("error") or r.get("mismatches"):
                print(f"   {r['id']}: " + (r.get("error") or "; ".join(
                    f"{m['regime']}.{m['field']} exp {m['expected']} got {m['got']}" for m in r["mismatches"])))
    for n, why in unavailable.items():
        print(f"{n:<16} unavailable: {why}")
    OUT.write_text(json.dumps(report, indent=2, default=str))
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
