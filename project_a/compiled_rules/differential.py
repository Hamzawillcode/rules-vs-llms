"""Differential test: a compiled rule module vs the hand-coded engine on random inputs.

    python -m project_a.compiled_rules.differential [--n 3000] [--seed 42]

Agreement is not proof (both could share a mistake), but every disagreement means
at least one implementation is wrong — a cheap, offline review aid.
"""
from __future__ import annotations

import argparse
import random
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from project_a.compiled_rules.compiler import GENERATED_DIR
from project_a.compiled_rules.runtime import APPROVED_MANIFEST, load_module_from_source, read_manifest, run_compute
from project_a.models import COMPARABLE_FIELDS, TaxInput
from project_a.tax_engine import RuleEngine

BOUNDARY_SALARIES = [550000, 550010, 775000, 775010, 785000, 5050000, 5085000, 10085000, 20100000, 50100000, 50500000]


def random_input(rng: random.Random) -> TaxInput:
    gross = rng.choice([rng.randint(1, 20) * 50000, rng.randint(100000, 3000000),
                        rng.randint(3000000, 80000000), rng.choice(BOUNDARY_SALARIES)])
    basic = rng.randint(0, gross // 2)
    hra = rng.randint(0, min(gross - basic, gross // 4)) if basic else 0
    return TaxInput(
        gross_salary=gross, age_category=rng.choice(["below_60", "60_to_79", "80_plus"]), basic_salary=basic,
        hra_received=hra, rent_paid=rng.choice([0, rng.randint(0, 900000)]) if hra else 0,
        metro_city=rng.random() < 0.5, section_80c=rng.choice([0, rng.randint(0, 300000)]),
        section_80ccd_1b=rng.choice([0, rng.randint(0, 100000)]),
        health_insurance_self=rng.choice([0, rng.randint(0, 80000)]),
        health_insurance_parents=rng.choice([0, rng.randint(0, 80000)]),
        parents_senior_citizen=rng.random() < 0.5, home_loan_interest=rng.choice([0, rng.randint(0, 400000)]))


@dataclass
class DiffReport:
    n_inputs: int
    field_disagreements: Counter = field(default_factory=Counter)
    examples: dict[tuple[str, str], dict[str, Any]] = field(default_factory=dict)
    max_abs_diff: Counter = field(default_factory=Counter)

    @property
    def total_tax_disagreements(self) -> int:
        return sum(n for (_, f), n in self.field_disagreements.items() if f == "total_tax")


def differential(source: str, n: int = 3000, seed: int = 42) -> DiffReport:
    module = load_module_from_source(source)
    engine, rng = RuleEngine(), random.Random(seed)
    rep = DiffReport(n)
    for _ in range(n):
        inp = random_input(rng)
        ref = engine.calculate(inp)
        for regime in ("old", "new"):
            got = run_compute(module.compute, inp, regime).comparable()
            exp = getattr(ref, regime).comparable()
            for f in COMPARABLE_FIELDS:
                if got[f] != exp[f]:
                    key = (regime, f)
                    rep.field_disagreements[key] += 1
                    rep.max_abs_diff[key] = max(rep.max_abs_diff[key], abs(got[f] - exp[f]))
                    rep.examples.setdefault(key, {"input": inp.to_dict(), "rules": exp[f], "compiled": got[f]})
    return rep


def approved_source(fy: str = "2024-25") -> str:
    entry = read_manifest(APPROVED_MANIFEST)[fy]
    return (GENERATED_DIR / entry["file"]).read_text()


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--file", type=Path, help="module to test (default: the approved one)")
    p.add_argument("--n", type=int, default=3000)
    p.add_argument("--seed", type=int, default=42)
    args = p.parse_args(argv)
    src = args.file.read_text() if args.file else approved_source()
    rep = differential(src, args.n, args.seed)
    print(f"{rep.n_inputs} inputs x 2 regimes; total_tax disagreements: {rep.total_tax_disagreements}")
    for key, cnt in rep.field_disagreements.most_common():
        print(f"  {key[0]}.{key[1]}: {cnt} (max |diff| {rep.max_abs_diff[key]:,})")
    return 0 if rep.total_tax_disagreements == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
