"""Implementation A — hand-coded rules.

Tax-rule DATA lives in rules/fy*.json (slabs, limits, rates, clause references).
This file holds only the calculation LOGIC, in statutory order:

  salary -> HRA exemption -> standard deduction -> house-property loss
  -> gross total income -> Chapter VI-A deductions -> total income (288A)
  -> tax on slabs -> 87A rebate -> surcharge (+ marginal relief) -> cess -> 288B

All arithmetic uses Decimal; every amount appended to `steps` carries the clause
it comes from, so each rupee in the answer is traceable.
"""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from decimal import ROUND_FLOOR, Decimal
from pathlib import Path
from typing import Any

from project_a.models import AgeCategory, ComparisonResult, RegimeResult, Step, TaxInput, recommend

log = logging.getLogger(__name__)

RULES_DIR = Path(__file__).parent / "rules"
D = Decimal


class RuleConfigError(ValueError):
    """The rule file is malformed — refuse to compute rather than compute wrongly."""


# ------------------------------------------------------------------ rule loading
def load_rules(fy: str = "2024-25", path: Path | None = None) -> dict[str, Any]:
    path = path or RULES_DIR / f"fy{fy.replace('-', '_')}.json"
    rules = json.loads(Path(path).read_text())
    validate_rules(rules)
    return rules


def validate_rules(rules: dict[str, Any]) -> None:
    """Structural checks that catch the typical editing mistakes when the law changes."""
    try:
        for regime in ("old", "new"):
            r = rules["regimes"][regime]
            for age_key, slabs in r["slabs_by_age"].items():
                uppers = [s["upto"] for s in slabs]
                if uppers[-1] is not None:
                    raise RuleConfigError(f"{regime}/{age_key}: last slab must be open-ended (upto=null)")
                if any(u is None for u in uppers[:-1]) or uppers[:-1] != sorted(uppers[:-1]):
                    raise RuleConfigError(f"{regime}/{age_key}: slab limits must be increasing")
                for s in slabs:
                    if not D("0") <= D(s["rate"]) < D("1"):
                        raise RuleConfigError(f"{regime}/{age_key}: rate {s['rate']} out of range")
            thresholds = [b["above"] for b in r["surcharge"]]
            if thresholds != sorted(thresholds):
                raise RuleConfigError(f"{regime}: surcharge thresholds must be increasing")
            for key in ("standard_deduction", "rebate_87a", "allows", "slabs_clause", "surcharge_clause"):
                if key not in r:
                    raise RuleConfigError(f"{regime}: missing '{key}'")
        D(rules["cess"]["rate"])
        rules["deductions"]["80c"]["cap"], rules["deductions"]["80d"]["self_cap"]
        rules["exemptions"]["hra"]["metro_fraction"], rules["house_property"]["self_occupied_interest_cap"]
    except (KeyError, TypeError) as exc:
        raise RuleConfigError(f"rule file missing or malformed field: {exc}") from exc


# ------------------------------------------------------------------ rounding helpers
def round_rupee(x: Decimal) -> int:
    """Nearest rupee, half up (used for cess and other fractional amounts in the breakdown)."""
    return int(x.quantize(D("1"), rounding="ROUND_HALF_UP"))


def round_to_nearest(amount: Decimal, multiple: int) -> int:
    """Sections 288A/288B: ignore paise, then round to nearest `multiple`; a last figure of 5+ rounds up."""
    rupees = int(amount.to_integral_value(rounding=ROUND_FLOOR))
    if multiple <= 1:
        return rupees
    remainder = rupees % multiple
    return rupees - remainder + (multiple if remainder * 2 >= multiple else 0)


def inr(n: int | Decimal) -> str:
    """Indian digit grouping: 1234567 -> '12,34,567'."""
    n = int(n)
    sign, digits = ("-" if n < 0 else ""), str(abs(n))
    if len(digits) <= 3:
        return sign + digits
    head, tail = digits[:-3], digits[-3:]
    groups = []
    while len(head) > 2:
        groups.insert(0, head[-2:])
        head = head[:-2]
    return sign + ",".join(([head] if head else []) + groups) + "," + tail


# ------------------------------------------------------------------ pure tax helpers
def slab_tax(income: Decimal, slabs: list[dict]) -> Decimal:
    """Progressive tax: each slice of income is taxed at its slab's rate."""
    tax, lower = D(0), D(0)
    for s in slabs:
        upper = D(s["upto"]) if s["upto"] is not None else None
        if income <= lower:
            break
        taxable_slice = (min(income, upper) if upper is not None else income) - lower
        tax += taxable_slice * D(s["rate"])
        if upper is None:
            break
        lower = upper
    return tax


def slab_breakdown(income: Decimal, slabs: list[dict]) -> str:
    parts, lower = [], D(0)
    for s in slabs:
        upper = D(s["upto"]) if s["upto"] is not None else None
        if income <= lower:
            break
        slice_ = (min(income, upper) if upper is not None else income) - lower
        rate = D(s["rate"])
        if rate:
            top = min(income, upper) if upper is not None else income
            parts.append(f"{inr(lower)}-{inr(top)} @ {rate * 100:.0f}% = {inr(round_rupee(slice_ * rate))}")
        if upper is None:
            break
        lower = upper
    return "; ".join(parts) or "income within nil slab"


@dataclass
class SurchargeResult:
    surcharge: Decimal
    rate: Decimal
    marginal_relief: Decimal
    threshold: int | None


def compute_surcharge(total_income: Decimal, tax: Decimal, slabs: list[dict], bands: list[dict]) -> SurchargeResult:
    """Surcharge at the band's rate, limited by marginal relief:
    tax + surcharge may not exceed (tax + surcharge at the band threshold) + (income - threshold)."""
    applicable = [b for b in bands if total_income > D(b["above"])]
    if not applicable or tax <= 0:
        return SurchargeResult(D(0), D(0), D(0), None)
    band = applicable[-1]
    idx = bands.index(band)
    rate = D(band["rate"])
    prev_rate = D(bands[idx - 1]["rate"]) if idx > 0 else D(0)
    threshold = D(band["above"])
    full = tax * rate
    cap_total = slab_tax(threshold, slabs) * (1 + prev_rate) + (total_income - threshold)
    allowed = max(D(0), cap_total - tax)
    surcharge = min(full, allowed)
    return SurchargeResult(surcharge, rate, full - surcharge, int(band["above"]))


# ------------------------------------------------------------------ engine
class RuleEngine:
    name = "rules"

    def __init__(self, fy: str = "2024-25", rules: dict[str, Any] | None = None):
        self.rules = rules or load_rules(fy)
        if rules is not None:
            validate_rules(rules)
        self.fy = self.rules["financial_year"]

    # ----------------------------------------------------- one regime
    def compute_regime(self, inp: TaxInput, regime: str) -> RegimeResult:
        R = self.rules
        cfg = R["regimes"][regime]
        allows = cfg["allows"]
        res = RegimeResult(regime=regime)
        steps = res.steps
        gross = D(inp.gross_salary)
        steps.append(Step("gross_salary", "Gross salary", inp.gross_salary, "Section 17(1)"))

        # 1. HRA exemption — s.10(13A) / Rule 2A (old regime only)
        hra = D(0)
        if allows["hra_exemption"] and inp.hra_received > 0 and inp.rent_paid > 0:
            h = R["exemptions"]["hra"]
            salary = D(inp.basic_salary)
            frac = D(h["metro_fraction"] if inp.metro_city else h["non_metro_fraction"])
            a = D(inp.hra_received)
            b = max(D(0), D(inp.rent_paid) - D(h["rent_excess_over_salary_fraction"]) * salary)
            c = frac * salary
            hra = min(a, b, c)
            steps.append(Step("hra_exemption", "HRA exemption", -round_rupee(hra), h["clause"],
                              f"least of HRA received {inr(int(a))}; rent - 10% of salary {inr(round_rupee(b))}; "
                              f"{frac * 100:.0f}% of salary {inr(round_rupee(c))}"))
        elif inp.hra_received > 0 and not allows["hra_exemption"]:
            steps.append(Step("hra_exemption", "HRA exemption not allowed", 0, cfg.get("disallow_clause", "")))
        res.hra_exemption = round_rupee(hra)

        # 2. Standard deduction — s.16(ia), limited to the salary itself
        salary_after_hra = gross - hra
        sd = min(D(cfg["standard_deduction"]["amount"]), salary_after_hra)
        res.standard_deduction = round_rupee(sd)
        steps.append(Step("standard_deduction", "Standard deduction", -res.standard_deduction,
                          cfg["standard_deduction"]["clause"]))
        income_from_salary = salary_after_hra - sd

        # 3. House property loss on self-occupied home — s.24(b), set off u/s 71(3A)
        hp_loss = D(0)
        if allows["home_loan_interest"] and inp.home_loan_interest > 0:
            hp = R["house_property"]
            hp_loss = min(D(inp.home_loan_interest), D(hp["self_occupied_interest_cap"]))
            steps.append(Step("house_property_loss", "Home-loan interest (self-occupied)", -round_rupee(hp_loss),
                              hp["clause"], f"claimed {inr(inp.home_loan_interest)}, cap {inr(hp['self_occupied_interest_cap'])}"))
        elif inp.home_loan_interest > 0:
            steps.append(Step("house_property_loss", "Home-loan interest not allowed", 0, cfg.get("disallow_clause", "")))
        res.house_property_loss = round_rupee(hp_loss)

        gti = max(D(0), income_from_salary - hp_loss)
        res.gross_total_income = round_rupee(gti)
        steps.append(Step("gross_total_income", "Gross total income", res.gross_total_income, "Section 80B(5)"))

        # 4. Chapter VI-A deductions (old regime only), capped at GTI — s.80A(2)
        if allows["chapter_via"]:
            dd = R["deductions"]
            d80c = min(D(inp.section_80c), D(dd["80c"]["cap"]))
            d80ccd = min(D(inp.section_80ccd_1b), D(dd["80ccd_1b"]["cap"]))
            senior_self = inp.age_category != AgeCategory.BELOW_60
            self_cap = dd["80d"]["self_cap_senior" if senior_self else "self_cap"]
            par_cap = dd["80d"]["parents_cap_senior" if inp.parents_senior_citizen else "parents_cap"]
            d80d = min(D(inp.health_insurance_self), D(self_cap)) + min(D(inp.health_insurance_parents), D(par_cap))
            for key, label, amt, claimed, clause in (
                ("deduction_80c", "Section 80C", d80c, inp.section_80c, dd["80c"]["clause"]),
                ("deduction_80ccd_1b", "Section 80CCD(1B)", d80ccd, inp.section_80ccd_1b, dd["80ccd_1b"]["clause"]),
                ("deduction_80d", "Section 80D", d80d, inp.health_insurance_self + inp.health_insurance_parents,
                 dd["80d"]["clause"] + f" (self cap {inr(self_cap)}, parents cap {inr(par_cap)})"),
            ):
                setattr(res, key, round_rupee(amt))
                if claimed:
                    steps.append(Step(key, label, -round_rupee(amt), clause, f"claimed {inr(claimed)}"))
            total_ded = min(d80c + d80ccd + d80d, gti)
            if total_ded > 0:
                capped = total_ded < d80c + d80ccd + d80d
                steps.append(Step("total_deductions", "Total Chapter VI-A deductions", -round_rupee(total_ded),
                                  "Chapter VI-A (ss. 80C, 80CCD(1B), 80D); " + dd["total_cap_clause"],
                                  "limited to gross total income" if capped else ""))
        else:
            total_ded = D(0)
            if inp.section_80c or inp.section_80ccd_1b or inp.health_insurance_self or inp.health_insurance_parents:
                steps.append(Step("total_deductions", "Chapter VI-A deductions not allowed", 0, cfg.get("disallow_clause", "")))
        res.total_deductions = round_rupee(total_ded)

        # 5. Total income, rounded u/s 288A
        rnd = R["rounding"]
        ti = round_to_nearest(gti - total_ded, rnd["total_income_to_nearest"])
        res.taxable_income = ti
        steps.append(Step("taxable_income", "Total (taxable) income", ti, rnd["total_income_clause"]))
        income = D(ti)

        # 6. Tax on slabs
        slabs = cfg["slabs_by_age"].get("all") or cfg["slabs_by_age"][inp.age_category.value]
        tax = slab_tax(income, slabs)
        res.tax_on_slabs = round_rupee(tax)
        steps.append(Step("tax_on_slabs", "Tax on slabs", res.tax_on_slabs, cfg["slabs_clause"],
                          slab_breakdown(income, slabs)))

        # 7. Section 87A rebate (resident individual)
        rb = cfg["rebate_87a"]
        rebate = D(0)
        if income <= D(rb["income_limit"]):
            rebate = min(tax, D(rb["max_rebate"]))
            detail = f"income {inr(ti)} <= {inr(rb['income_limit'])}"
        elif rb["marginal_relief"] and tax > income - D(rb["income_limit"]):
            rebate = tax - (income - D(rb["income_limit"]))
            detail = f"marginal relief: tax limited to income above {inr(rb['income_limit'])} = {inr(int(income) - rb['income_limit'])}"
        else:
            detail = ""
        res.rebate_87a = round_rupee(rebate)
        if rebate:
            steps.append(Step("rebate_87a", "Rebate u/s 87A", -res.rebate_87a, rb["clause"], detail))
        tax_after_rebate = tax - rebate

        # 8. Surcharge with marginal relief
        sc = compute_surcharge(income, tax_after_rebate, slabs, cfg["surcharge"])
        res.surcharge = round_rupee(sc.surcharge)
        if sc.threshold is not None:
            detail = f"{sc.rate * 100:.0f}% (income above {inr(sc.threshold)})"
            if sc.marginal_relief > 0:
                detail += f"; marginal relief {inr(round_rupee(sc.marginal_relief))}"
            steps.append(Step("surcharge", "Surcharge", res.surcharge, cfg["surcharge_clause"], detail))

        # 9. Health & education cess
        cess = (tax_after_rebate + sc.surcharge) * D(R["cess"]["rate"])
        res.cess = round_rupee(cess)
        steps.append(Step("cess", "Health & education cess", res.cess, R["cess"]["clause"],
                          f"{D(R['cess']['rate']) * 100:.0f}% of {inr(round_rupee(tax_after_rebate + sc.surcharge))}"))

        # 10. Total, rounded u/s 288B
        total = round_to_nearest(tax_after_rebate + sc.surcharge + cess, rnd["tax_to_nearest"])
        res.total_tax = total
        steps.append(Step("total_tax", "Total tax payable", total, rnd["tax_clause"],
                          f"before rounding {tax_after_rebate + sc.surcharge + cess:,.2f}"))
        return res

    # ----------------------------------------------------- both regimes
    def calculate(self, inp: TaxInput) -> ComparisonResult:
        old = self.compute_regime(inp, "old")
        new = self.compute_regime(inp, "new")
        rec, savings = recommend(old.total_tax, new.total_tax)
        totals = {"old": old.total_tax, "new": new.total_tax}
        if rec == "either":
            expl = f"Both regimes give the same tax (Rs {inr(old.total_tax)})."
        else:
            other = "new" if rec == "old" else "old"
            expl = (f"The {rec} regime is cheaper by Rs {inr(savings)} "
                    f"(Rs {inr(totals[rec])} vs Rs {inr(totals[other])}).")
        log.debug("rules FY%s: old=%s new=%s rec=%s", self.fy, old.total_tax, new.total_tax, rec)
        return ComparisonResult(self.name, old, new, rec, savings, expl,
                                meta={"fy": self.fy, "rules_version": self.rules["version"]})


def format_breakdown(result: ComparisonResult) -> str:
    """Human-readable explanation of both regimes, one clause per line."""
    lines = []
    for r in (result.old, result.new):
        lines.append(f"--- {r.regime.upper()} REGIME ---")
        for s in r.steps:
            amt = f"{inr(s.amount):>14}" if s.amount or s.key in ("total_tax", "taxable_income") else " " * 14
            lines.append(f"{s.label:<38}{amt}   [{s.clause}]" + (f"\n{'':<40}{s.detail}" if s.detail else ""))
    lines.append(f"RECOMMENDATION: {result.explanation}")
    return "\n".join(lines)
