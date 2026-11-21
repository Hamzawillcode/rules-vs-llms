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
PICK_CATEGORIES = ["hand-worked golden", "new slab boundary", "old slab boundary", "87A new regime", "87A old regime",
                   "surcharge / marginal relief", "HRA", "80C cap", "80D parents", "home-loan interest", "random profile"]
FIELDS = ["id", "fy", "gross_salary", "age_category", "basic_salary", "hra_received", "rent_paid", "metro_city",
          "section_80c", "section_80ccd_1b", "health_insurance_self", "health_insurance_parents",
          "parents_senior_citizen", "home_loan_interest", "ours_old", "ours_new", "official_old", "official_new", "notes"]


def make(n: int = 32) -> None:
    rows = []
    for fy in ("2024-25", "2025-26"):
        cases = json.loads((DATA / f"test_cases_fy{fy.replace('-', '_')}.json").read_text())["cases"]
        eng = RuleEngine(fy)
        per_cat = {}
        for c in cases:
            per_cat.setdefault(c["category"], []).append(c)
        quota = 22 if fy == "2024-25" else n - 22
        picked = []
        while len(picked) < quota:
            progressed = False
            for cat in PICK_CATEGORIES:
                if per_cat.get(cat) and len(picked) < quota:
                    picked.append(per_cat[cat].pop(len(per_cat[cat]) // 2))
                    progressed = True
            if not progressed:
                break
        for c in picked:
            inp = TaxInput.from_dict(c["input"]).to_dict()
            r = eng.calculate(TaxInput.from_dict(c["input"]))
            rows.append({"id": c["id"], "fy": fy, **inp, "ours_old": r.old.total_tax, "ours_new": r.new.total_tax,
                         "official_old": "", "official_new": "", "notes": ""})
    with SHEET.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=FIELDS)
        w.writeheader()
        w.writerows(rows)
    print(f"wrote {len(rows)} cases to {SHEET} - fill official_old/official_new from the official calculator")


def compare() -> int:
    rows = list(csv.DictReader(SHEET.open()))
    filled = [r for r in rows if r["official_old"].strip() and r["official_new"].strip()]
    match = [r for r in filled if int(float(r["official_old"])) == int(r["ours_old"]) and int(float(r["official_new"])) == int(r["ours_new"])]
    print(f"{len(filled)}/{len(rows)} rows filled; {len(match)}/{len(filled)} match to the rupee")
    for r in filled:
        if r not in match:
            print(f"  MISMATCH {r['id']}: ours old {r['ours_old']} new {r['ours_new']} | official old {r['official_old']} new {r['official_new']}")
    out = {"rows": len(rows), "filled": len(filled), "matched": len(match),
           "mismatches": [r["id"] for r in filled if r not in match]}
    (DATA.parent.parent / "results" / "official_calculator_check.json").write_text(json.dumps(out, indent=1))
    return 0 if len(filled) == len(match) else 1


if __name__ == "__main__":
    cmd = sys.argv[1] if len(sys.argv) > 1 else "make"
    sys.exit(make() if cmd == "make" else compare())
