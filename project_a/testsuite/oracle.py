"""Independent test oracle — a SECOND, deliberately different implementation used only to
produce expected values for the 200+ case suite.

Independence from tax_engine/ (N-version testing):
  * no shared code, no JSON rule file: constants are written inline, read from the Act;
  * exact rational arithmetic (fractions.Fraction) instead of Decimal;
  * straight-line formulas instead of a config-driven loop.
The oracle is itself checked against the hand-worked golden cases. When oracle and engine
disagree, at least one is wrong and the case is investigated — never silently accepted.
"""
from __future__ import annotations

import math
from fractions import Fraction as F

L = 100_000  # one lakh

NEW_SLABS = {
    "2024-25": [(3 * L, 0), (7 * L, F(5, 100)), (10 * L, F(10, 100)), (12 * L, F(15, 100)), (15 * L, F(20, 100)), (None, F(30, 100))],
    # Finance Act 2025: 0-4L nil, 4-8 5%, 8-12 10%, 12-16 15%, 16-20 20%, 20-24 25%, above 24L 30%
    "2025-26": [(4 * L, 0), (8 * L, F(5, 100)), (12 * L, F(10, 100)), (16 * L, F(15, 100)), (20 * L, F(20, 100)),
                (24 * L, F(25, 100)), (None, F(30, 100))],
}
OLD_SLABS = {  # unchanged between the two years
    "below_60": [(250000, 0), (5 * L, F(5, 100)), (10 * L, F(20, 100)), (None, F(30, 100))],
    "60_to_79": [(3 * L, 0), (5 * L, F(5, 100)), (10 * L, F(20, 100)), (None, F(30, 100))],
    "80_plus": [(5 * L, 0), (10 * L, F(20, 100)), (None, F(30, 100))],
}
REBATE = {  # (income limit, max rebate, marginal relief?)
    ("2024-25", "new"): (7 * L, 25000, True), ("2025-26", "new"): (12 * L, 60000, True),
    ("2024-25", "old"): (5 * L, 12500, False), ("2025-26", "old"): (5 * L, 12500, False),
}
SURCHARGE = {"old": [(50 * L, F(10, 100)), (100 * L, F(15, 100)), (200 * L, F(25, 100)), (500 * L, F(37, 100))],
             "new": [(50 * L, F(10, 100)), (100 * L, F(15, 100)), (200 * L, F(25, 100))]}


def _slab(income, slabs) -> F:
    tax, lo = F(0), 0
    for hi, rate in slabs:
        if income <= lo:
            break
        top = income if hi is None else min(income, hi)
        tax += (top - lo) * rate
        if hi is None:
            break
        lo = hi
    return tax


def _half_up(x: F) -> int:
    return math.floor(x + F(1, 2))


def _nearest_ten(x: F) -> int:  # sections 288A/288B: drop paise, then nearest 10 (5 rounds up)
    r = math.floor(x)
    return (r + 5) // 10 * 10


def oracle(inp: dict, regime: str, fy: str = "2024-25") -> dict[str, int]:
    age = inp["age_category"]
    gross = inp["gross_salary"]
    old = regime == "old"
    slabs = OLD_SLABS[age] if old else NEW_SLABS[fy]

    hra = F(0)
    if old and inp.get("hra_received", 0) > 0 and inp.get("rent_paid", 0) > 0:
        basic = inp.get("basic_salary", 0)
        hra = min(F(inp["hra_received"]), max(F(0), inp["rent_paid"] - F(basic, 10)),
                  F(basic, 2) if inp.get("metro_city") else F(basic * 2, 5))
    sd = min(F(50000 if old else 75000), gross - hra)
    hp = F(min(inp.get("home_loan_interest", 0), 200000)) if old else F(0)
    gti = max(F(0), gross - hra - sd - hp)

    d80c = d80ccd = d80d = 0
    if old:
        d80c = min(inp.get("section_80c", 0), 150000)
        d80ccd = min(inp.get("section_80ccd_1b", 0), 50000)
        d80d = (min(inp.get("health_insurance_self", 0), 25000 if age == "below_60" else 50000)
                + min(inp.get("health_insurance_parents", 0), 50000 if inp.get("parents_senior_citizen") else 25000))
    ded = min(F(d80c + d80ccd + d80d), gti)
    ti = _nearest_ten(gti - ded)

    tax = _slab(ti, slabs)
    limit, max_rebate, relief = REBATE[(fy, regime)]
    rebate = F(0)
    if ti <= limit:
        rebate = min(tax, F(max_rebate))
    elif relief and tax > ti - limit:
        rebate = tax - (ti - limit)
    net = tax - rebate

    surcharge = F(0)
    bands = [b for b in SURCHARGE[regime] if ti > b[0]]
    if bands and net > 0:
        t, rate = bands[-1]
        idx = SURCHARGE[regime].index(bands[-1])
        prev_rate = SURCHARGE[regime][idx - 1][1] if idx else F(0)
        cap = _slab(t, slabs) * (1 + prev_rate) + (ti - t)
        surcharge = min(net * rate, max(F(0), cap - net))
    cess = (net + surcharge) * F(4, 100)
    return {
        "hra_exemption": _half_up(hra), "standard_deduction": _half_up(sd), "house_property_loss": _half_up(hp),
        "gross_total_income": _half_up(gti), "deduction_80c": d80c, "deduction_80ccd_1b": d80ccd,
        "deduction_80d": d80d, "total_deductions": _half_up(ded), "taxable_income": ti,
        "tax_on_slabs": _half_up(tax), "rebate_87a": _half_up(rebate), "surcharge": _half_up(surcharge),
        "cess": _half_up(cess), "total_tax": _nearest_ten(net + surcharge + cess),
    }
