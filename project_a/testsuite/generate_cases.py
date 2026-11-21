"""Generate the Project A test suite (>=200 cases per FY) with expected tax from the independent oracle.

    python -m project_a.testsuite.generate_cases

Writes project_a/data/test_cases_fy2024_25.json and test_cases_fy2025_26.json.
Every threshold in scope gets cases just below, at, and just above it. A seeded random
block adds realistic mixed profiles. The 8 hand-worked golden cases are included as-is.
"""
from __future__ import annotations

import json
import random
from pathlib import Path

from project_a.testsuite.oracle import L, oracle
from shared.config import RANDOM_SEED

DATA = Path(__file__).resolve().parent.parent / "data"
AGES = ("below_60", "60_to_79", "80_plus")


def _case(cid: str, category: str, inp: dict, fy: str) -> dict:
    inp = {"age_category": "below_60", **inp}
    return {"id": cid, "category": category, "input": inp,
            "expected": {r: oracle(inp, r, fy) for r in ("old", "new")}}


def build(fy: str) -> list[dict]:
    cases: list[dict] = []
    add = lambda cid, cat, inp: cases.append(_case(f"{fy}:{cid}", cat, inp, fy))  # noqa: E731
    offsets = (-10, 0, 10)

    # 1. new-regime slab boundaries (taxable = gross - 75,000)
    new_t = [3 * L, 7 * L, 10 * L, 12 * L, 15 * L] if fy == "2024-25" else [4 * L, 8 * L, 12 * L, 16 * L, 20 * L, 24 * L]
    for t in new_t:
        for o in offsets:
            add(f"new_slab_{t}_{o:+d}", "new slab boundary", {"gross_salary": t + o + 75000})
    # 2. old-regime slab boundaries by age (taxable = gross - 50,000)
    for age in AGES:
        for t in (250000, 3 * L, 5 * L, 10 * L):
            for o in offsets:
                add(f"old_slab_{age}_{t}_{o:+d}", "old slab boundary", {"gross_salary": t + o + 50000, "age_category": age})
    # 3. 87A rebate + marginal relief
    lim = 7 * L if fy == "2024-25" else 12 * L
    for ti in (lim - 10, lim, lim + 10, lim + 5000, lim + 10000, lim + 20000, lim + 27770, lim + 27780,
               lim + 70580, lim + 70600, lim + 100000):
        add(f"87A_new_{ti}", "87A new regime", {"gross_salary": ti + 75000})
    for age in AGES:
        for ti in (5 * L, 5 * L + 10):
            add(f"87A_old_{age}_{ti}", "87A old regime", {"gross_salary": ti + 50000, "age_category": age})
    # 4. surcharge thresholds with marginal relief (both regimes; gross chosen on the new-regime taxable)
    for t in (50 * L, 100 * L, 200 * L, 500 * L):
        for o in (-10, 0, 10, 5000, 50000, 500000, 2000000):
            add(f"surcharge_{t}_{o:+d}", "surcharge / marginal relief", {"gross_salary": t + o + 75000})
            add(f"surcharge_old_{t}_{o:+d}", "surcharge / marginal relief", {"gross_salary": t + o + 50000})
    # 5. HRA: each of the three limbs binding, metro and non-metro, rent below 10% of salary
    hra_cases = {
        "received_binds": dict(basic_salary=600000, hra_received=100000, rent_paid=400000),
        "rent_binds": dict(basic_salary=600000, hra_received=300000, rent_paid=200000),
        "pct_binds": dict(basic_salary=400000, hra_received=300000, rent_paid=600000),
        "rent_below_10pct": dict(basic_salary=600000, hra_received=200000, rent_paid=50000),
        "no_rent": dict(basic_salary=600000, hra_received=200000, rent_paid=0),
    }
    for name, kw in hra_cases.items():
        for metro in (True, False):
            add(f"hra_{name}_{'metro' if metro else 'nonmetro'}", "HRA", {"gross_salary": 1500000, "metro_city": metro, **kw})
    # 6. deduction caps
    for v in (149990, 150000, 150010, 300000):
        add(f"80c_{v}", "80C cap", {"gross_salary": 1200000, "section_80c": v})
    for v in (49990, 50000, 60000):
        add(f"80ccd1b_{v}", "80CCD(1B) cap", {"gross_salary": 1200000, "section_80ccd_1b": v})
    for age, vals in (("below_60", (24990, 25000, 30000)), ("60_to_79", (49990, 50000, 60000)), ("80_plus", (50000, 60000))):
        for v in vals:
            add(f"80d_self_{age}_{v}", "80D self", {"gross_salary": 1200000, "age_category": age, "health_insurance_self": v})
    for senior, vals in ((False, (25000, 30000)), (True, (49990, 50000, 60000))):
        for v in vals:
            add(f"80d_parents_{'senior' if senior else 'young'}_{v}", "80D parents",
                {"gross_salary": 1200000, "health_insurance_parents": v, "parents_senior_citizen": senior})
    # 7. home-loan interest cap
    for v in (199990, 200000, 250000):
        add(f"homeloan_{v}", "home-loan interest", {"gross_salary": 1500000, "home_loan_interest": v})
    # 8. deductions larger than GTI, standard deduction above salary
    add("ded_exceed_gti", "VI-A capped at GTI", {"gross_salary": 250000, "section_80c": 150000, "section_80ccd_1b": 50000,
                                                  "health_insurance_self": 25000, "home_loan_interest": 50000})
    add("hp_loss_exceeds_salary", "VI-A capped at GTI", {"gross_salary": 180000, "home_loan_interest": 200000, "section_80c": 100000})
    for g in (30000, 50000, 75000, 100000):
        add(f"sd_small_salary_{g}", "standard deduction cap", {"gross_salary": g})
    # 9. rounding (288A on income ending in 4 / 5)
    for g in (800014, 800015, 1234564, 1234565):
        add(f"rounding_{g}", "rounding 288A/288B", {"gross_salary": g})
    # 10. seeded realistic profiles
    rng = random.Random(RANDOM_SEED)
    for i in range(100):
        gross = rng.choice([rng.randint(4, 30) * 50000, rng.randint(300000, 4000000), rng.randint(4000000, 30000000)])
        basic = rng.randint(gross // 3, gross // 2)
        hra = rng.randint(0, gross // 5) if rng.random() < 0.7 else 0
        add(f"random_{i:03d}", "random profile", {
            "gross_salary": gross, "age_category": rng.choice(AGES),
            "basic_salary": basic, "hra_received": min(hra, gross - basic),
            "rent_paid": rng.randint(60000, 900000) if hra else 0, "metro_city": rng.random() < 0.4,
            "section_80c": rng.choice([0, 50000, 100000, 150000, rng.randint(0, 200000)]),
            "section_80ccd_1b": rng.choice([0, 0, 50000, rng.randint(0, 60000)]),
            "health_insurance_self": rng.choice([0, 15000, 25000, rng.randint(0, 60000)]),
            "health_insurance_parents": rng.choice([0, 0, 30000, rng.randint(0, 60000)]),
            "parents_senior_citizen": rng.random() < 0.5,
            "home_loan_interest": rng.choice([0, 0, 0, rng.randint(50000, 350000)])})
    return cases


def main() -> None:
    golden = json.loads((DATA / "golden_cases.json").read_text())["cases"]
    for fy in ("2024-25", "2025-26"):
        cases = build(fy)
        if fy == "2024-25":  # hand-worked cases keep their hand-computed expected values
            cases = [{"id": f"{fy}:{g['id']}", "category": "hand-worked golden", "input": g["input"],
                      "expected": g["expected"]} for g in golden] + cases
        out = DATA / f"test_cases_fy{fy.replace('-', '_')}.json"
        out.write_text(json.dumps({"fy": fy, "expected_source": "independent oracle (project_a/testsuite/oracle.py); "
                                   "golden cases hand-worked", "n": len(cases), "cases": cases}, indent=1))
        print(f"{fy}: {len(cases)} cases -> {out.name}")


if __name__ == "__main__":
    main()
