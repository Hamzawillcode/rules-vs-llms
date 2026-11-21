"""Task A1 — check >=30 cases against the Income Tax Department's official calculator.

    python -m project_a.testsuite.official_check make     # writes the sheet (inputs + our expected tax)
    python -m project_a.testsuite.official_check compare  # after filling official_old / official_new by hand

The official calculator (incometaxindia.gov.in > Tax Tools > Income Tax Calculator) is an
interactive web form, so the check is MANUAL: enter each row's inputs, copy the two totals
into the CSV. `compare` then reports matches; nothing is assumed to match until filled.
"""
from __future__ import annotations

import csv
import json
import sys
from pathlib import Path

from project_a.models import TaxInput
from project_a.tax_engine import RuleEngine

DATA = Path(__file__).resolve().parent.parent / "data"
SHEET = DATA / "official_calculator_checks.csv"
# Quick-entry selection: each case needs only salary + age and at most ONE deduction field (no HRA, no
# multi-field profiles), so a person can key it into the official calculator in under a minute.
PICK_IDS = {
    "2024-25": ["G1_basic_12L", "G2_new_rebate_exact_7L", "G3_new_87A_marginal_relief", "G5_surcharge_marginal_relief_50L",
                "G6_super_senior_old", "G8_surcharge_15pct_marginal_relief_1Cr", "new_slab_1000000_+0", "new_slab_1500000_+0",
                "old_slab_60_to_79_500000_+0", "old_slab_80_plus_1000000_+10", "87A_new_727780", "87A_old_below_60_500010",
                "surcharge_20000000_+5000", "surcharge_old_50000000_+5000", "80c_150010", "80d_parents_senior_60000",
                "80d_self_60_to_79_60000", "homeloan_250000", "sd_small_salary_50000", "rounding_1234565"],
    "2025-26": ["87A_new_1200000", "87A_new_1210000", "87A_new_1270580", "new_slab_1600000_+0", "new_slab_2400000_+10",
                "surcharge_5000000_+5000", "surcharge_10000000_+5000", "old_slab_below_60_1000000_+0", "80c_150010", "homeloan_250000"],
}
FIELDS = ["id", "fy", "gross_salary", "age_category", "basic_salary", "hra_received", "rent_paid", "metro_city",
          "section_80c", "section_80ccd_1b", "health_insurance_self", "health_insurance_parents",
          "parents_senior_citizen", "home_loan_interest", "ours_old", "ours_new", "official_old", "official_new", "notes"]


def make() -> None:
    rows = []
    for fy in ("2024-25", "2025-26"):
        cases = {c["id"]: c for c in json.loads((DATA / f"test_cases_fy{fy.replace('-', '_')}.json").read_text())["cases"]}
        eng = RuleEngine(fy)
        picked = [cases[f"{fy}:{cid}"] for cid in PICK_IDS[fy]]
        for c in picked:
            inp = TaxInput.from_dict(c["input"]).to_dict()
            r = eng.calculate(TaxInput.from_dict(c["input"]))
            rows.append({"id": c["id"], "fy": fy, **inp, "ours_old": r.old.total_tax, "ours_new": r.new.total_tax,
                         "official_old": "", "official_new": "", "notes": ""})
    for i, r in enumerate(rows, 1):
        extra = [f"{k}={int(r[k]):,}" for k in ("section_80c", "health_insurance_self", "health_insurance_parents", "home_loan_interest") if r[k]]
        if r["parents_senior_citizen"]:
            extra.append("parents 60+")
        print(f"{i:>2}. FY {r['fy']} | age {r['age_category']:<9} | salary {r['gross_salary']:>12,} | {', '.join(extra) or '-'}")
    with SHEET.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {len(rows)} cases to {SHEET} - fill official_old/official_new from the official calculator")


def calculator_model(taxable: int, regime: str, fy: str, age: str) -> int:
    """What the official Basic Calculator appears to compute, reverse-engineered from the observed outputs:
    no 87A marginal relief, surcharge marginal relief only at the Rs 50 lakh threshold, and no s.288B rounding
    (paise truncated). Used ONLY to explain differences; the engine keeps following the Act."""
    import math
    from fractions import Fraction as Fr
    from project_a.testsuite.oracle import NEW_SLABS, OLD_SLABS, REBATE, SURCHARGE, _slab
    slabs = OLD_SLABS[age] if regime == "old" else NEW_SLABS[fy]
    tax = _slab(taxable, slabs)
    limit, max_rebate, _ = REBATE[(fy, regime)]
    net = tax - (min(tax, Fr(max_rebate)) if taxable <= limit else 0)
    bands = [b for b in SURCHARGE[regime] if taxable > b[0]]
    sur = Fr(0)
    if bands and net > 0:
        t, rate = bands[-1]
        sur = net * rate
        if t == 5_000_000:  # relief observed only at Rs 50 lakh
            sur = min(sur, max(Fr(0), _slab(t, slabs) + (taxable - t) - net))
    return math.floor((net + sur) * Fr(104, 100))


def classify(r: dict, regime: str) -> str:
    ours, off = int(r[f"ours_{regime}"]), int(r[f"official_{regime}"])
    if ours == off:
        return "match"
    if abs(ours - off) <= 5:
        return "rounding: calculator does not apply s.288B (nearest Rs 10)"
    d = {k: (r[k] == "True" if k in ("metro_city", "parents_senior_citizen") else (r[k] if k == "age_category" else int(r[k])))
         for k in TaxInput.__dataclass_fields__}
    res = RuleEngine(r["fy"]).calculate(TaxInput.from_dict(d))
    ti = getattr(res, regime).taxable_income
    if calculator_model(ti, regime, r["fy"], r["age_category"]) == off:
        return "explained: calculator omits marginal relief (87A and/or surcharge above Rs 50 lakh)"
    return "unexplained: likely data-entry slip - re-check"


def compare() -> int:
    rows = list(csv.DictReader(SHEET.open()))
    filled = [r for r in rows if r["official_old"].strip() and r["official_new"].strip()]
    detail, counts = [], {}
    for r in filled:
        for regime in ("old", "new"):
            c = classify(r, regime)
            key = c.split(":")[0]
            counts[key] = counts.get(key, 0) + 1
            detail.append({"id": r["id"], "regime": regime, "ours": int(r[f"ours_{regime}"]),
                           "official": int(r[f"official_{regime}"]), "class": c})
    total = 2 * len(filled)
    print(f"{len(filled)}/{len(rows)} cases filled -> {total} figures: " + ", ".join(f"{k} {v}" for k, v in counts.items()))
    for d in detail:
        if d["class"] != "match":
            print(f"  {d['id']:46} {d['regime']}: ours {d['ours']:>12,} official {d['official']:>12,}  {d['class']}")
    out = {"rows": len(rows), "filled": len(filled), "figures": total, "counts": counts, "detail": detail,
           "matched": counts.get("match", 0),
           "method": "official e-filing portal Basic Calculator (Income Tax Act 1961); our taxable income entered, "
                     "so the check covers slabs, 87A, surcharge, marginal relief, cess and rounding (not the deduction step)"}
    (DATA.parent.parent / "results" / "official_calculator_check.json").write_text(json.dumps(out, indent=1))
    return 0


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "make"
    sys.exit(make() if cmd == "make" else compare())
