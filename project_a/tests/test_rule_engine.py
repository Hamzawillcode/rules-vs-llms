"""Hand-coded rule engine + input validation. Phase 3 adds the 200+ case suite; these are the basics."""
from __future__ import annotations

import copy
import json
from decimal import Decimal
from pathlib import Path

import pytest

from project_a.models import COMPARABLE_FIELDS, AgeCategory, InputError, TaxInput
from project_a.tax_engine.engine import (
    RuleConfigError, RuleEngine, format_breakdown, inr, load_rules, round_to_nearest, slab_tax, validate_rules,
)

GOLDEN = json.loads((Path(__file__).parent.parent / "data" / "golden_cases.json").read_text())["cases"]
ENGINE = RuleEngine()


def calc(**kw):
    kw.setdefault("age_category", "below_60")
    return ENGINE.calculate(TaxInput(**kw))


# ------------------------------------------------------------------ golden (hand-worked) cases
@pytest.mark.parametrize("case", GOLDEN, ids=[c["id"] for c in GOLDEN])
def test_golden_cases(case):
    result = ENGINE.calculate(TaxInput.from_dict(case["input"]))
    for regime, expected in case["expected"].items():
        got = getattr(result, regime).comparable()
        assert {k: got[k] for k in expected} == expected


# ------------------------------------------------------------------ input validation
@pytest.mark.parametrize("kwargs, msg", [
    ({"gross_salary": -1}, "negative"),
    ({"gross_salary": 0}, "greater than zero"),
    ({"gross_salary": 100000.5}, "whole number"),
    ({"gross_salary": True}, "whole number"),
    ({"gross_salary": 10**12}, "exceeds"),
    ({"gross_salary": 500000, "basic_salary": 600000}, "basic_salary cannot exceed"),
    ({"gross_salary": 500000, "basic_salary": 300000, "hra_received": 300000}, "cannot exceed gross_salary"),
    ({"gross_salary": 500000, "hra_received": 100000, "rent_paid": 120000}, "basic_salary is needed"),
    ({"gross_salary": 500000, "metro_city": "yes"}, "true/false"),
])
def test_invalid_inputs_rejected(kwargs, msg):
    with pytest.raises(InputError, match=msg):
        TaxInput(age_category="below_60", **kwargs)


def test_age_category_validation_and_mapping():
    with pytest.raises(InputError):
        TaxInput(gross_salary=100000, age_category="teenager")
    assert AgeCategory.from_age(59) is AgeCategory.BELOW_60
    assert AgeCategory.from_age(60) is AgeCategory.SENIOR_60_TO_79
    assert AgeCategory.from_age(80) is AgeCategory.SUPER_SENIOR_80_PLUS
    with pytest.raises(InputError):
        AgeCategory.from_age(130)


def test_from_dict_rejects_unknown_fields():
    with pytest.raises(InputError, match="unknown"):
        TaxInput.from_dict({"gross_salary": 1, "age_category": "below_60", "capital_gains": 5})


# ------------------------------------------------------------------ components
def test_standard_deduction_by_regime_and_capped_at_salary():
    r = calc(gross_salary=1000000)
    assert (r.old.standard_deduction, r.new.standard_deduction) == (50000, 75000)
    small = calc(gross_salary=40000)
    assert small.old.standard_deduction == 40000 and small.new.taxable_income == 0


def test_hra_non_metro_uses_40_percent():
    r = calc(gross_salary=1000000, basic_salary=400000, hra_received=200000, rent_paid=300000, metro_city=False)
    # least of 2,00,000 ; 3,00,000 - 40,000 = 2,60,000 ; 40% x 4,00,000 = 1,60,000
    assert r.old.hra_exemption == 160000 and r.new.hra_exemption == 0


def test_hra_zero_when_rent_below_10_percent_of_salary():
    r = calc(gross_salary=1000000, basic_salary=500000, hra_received=200000, rent_paid=40000)
    assert r.old.hra_exemption == 0


def test_deduction_caps_old_regime():
    r = calc(gross_salary=2000000, section_80c=300000, section_80ccd_1b=90000,
             health_insurance_self=40000, health_insurance_parents=70000, parents_senior_citizen=False)
    assert (r.old.deduction_80c, r.old.deduction_80ccd_1b, r.old.deduction_80d) == (150000, 50000, 50000)


def test_80d_senior_limits():
    senior = TaxInput(gross_salary=2000000, age_category="60_to_79", health_insurance_self=60000,
                      health_insurance_parents=60000, parents_senior_citizen=True)
    assert ENGINE.calculate(senior).old.deduction_80d == 100000


def test_new_regime_disallows_old_regime_deductions():
    r = calc(gross_salary=2000000, section_80c=150000, section_80ccd_1b=50000, health_insurance_self=25000,
             home_loan_interest=200000)
    assert r.new.total_deductions == 0 and r.new.house_property_loss == 0
    assert r.old.total_deductions == 225000 and r.old.house_property_loss == 200000


def test_deductions_capped_at_gross_total_income():
    r = calc(gross_salary=200000, section_80c=150000, section_80ccd_1b=50000, health_insurance_self=25000)
    assert r.old.gross_total_income == 150000 and r.old.total_deductions == 150000 and r.old.taxable_income == 0


@pytest.mark.parametrize("gross, regime, rebate, total", [
    (550000, "old", 12500, 0),      # taxable 5,00,000: full rebate
    (550010, "old", 0, 13000),      # taxable 5,00,010: no rebate, no marginal relief in old regime (12,502 + cess)
    (775000, "new", 20000, 0),      # taxable 7,00,000
    (775010, "new", 19991, 10),     # taxable 7,00,010: tax 20,001 limited to 10 by marginal relief
])
def test_87a_rebate_boundaries(gross, regime, rebate, total):
    r = getattr(calc(gross_salary=gross), regime)
    assert (r.rebate_87a, r.total_tax) == (rebate, total)


def test_cess_is_4_percent_of_tax_plus_surcharge():
    r = calc(gross_salary=6000000)
    for reg in (r.old, r.new):
        net = reg.tax_on_slabs - reg.rebate_87a + reg.surcharge
        assert reg.cess == round(net * 0.04)


def test_new_regime_surcharge_capped_at_25_percent():
    r = calc(gross_salary=60000000)  # 6 crore
    old_rate = r.old.surcharge / (r.old.tax_on_slabs)
    new_rate = r.new.surcharge / (r.new.tax_on_slabs)
    assert round(old_rate, 2) == 0.37 and round(new_rate, 2) == 0.25


def test_regime_comparison_and_recommendation():
    r = calc(gross_salary=1200000)
    assert r.recommended == "new" and r.savings == r.old.total_tax - r.new.total_tax
    tie = calc(gross_salary=300000)
    assert tie.recommended == "either" and tie.savings == 0


# ------------------------------------------------------------------ helpers, config, traceability
def test_rounding_288a_288b():
    assert round_to_nearest(Decimal("725017"), 10) == 725020
    assert round_to_nearest(Decimal("725014"), 10) == 725010
    assert round_to_nearest(Decimal("23402.08"), 10) == 23400
    assert round_to_nearest(Decimal("23405.99"), 10) == 23410  # paise ignored first, then 5 rounds up


def test_slab_tax_progressive():
    slabs = load_rules()["regimes"]["new"]["slabs_by_age"]["all"]
    assert slab_tax(Decimal(300000), slabs) == 0
    assert slab_tax(Decimal(1500000), slabs) == 140000


def test_inr_formatting():
    assert inr(1800000) == "18,00,000" and inr(999) == "999" and inr(-150000) == "-1,50,000"


def test_rule_file_validation_catches_editing_mistakes():
    rules = load_rules()
    bad = copy.deepcopy(rules)
    bad["regimes"]["new"]["slabs_by_age"]["all"][1]["upto"] = 200000  # out of order
    with pytest.raises(RuleConfigError, match="increasing"):
        validate_rules(bad)
    bad = copy.deepcopy(rules)
    bad["regimes"]["old"]["slabs_by_age"]["below_60"][1]["rate"] = "5"  # 500%, a typo
    with pytest.raises(RuleConfigError, match="out of range"):
        validate_rules(bad)
    bad = copy.deepcopy(rules)
    del bad["cess"]
    with pytest.raises(RuleConfigError):
        validate_rules(bad)


def test_every_nonzero_amount_traces_to_a_clause():
    r = ENGINE.calculate(TaxInput.from_dict(GOLDEN[3]["input"]))  # G4: every component used
    for reg in (r.old, r.new):
        step_keys = {s.key for s in reg.steps if s.clause}
        for f in COMPARABLE_FIELDS:
            if reg.comparable()[f] and f not in ("total_deductions", "gross_total_income"):
                assert f in step_keys, f"{reg.regime}.{f} has no clause"
    assert "Section 87A" in format_breakdown(r)


def test_engine_is_deterministic():
    inp = TaxInput.from_dict(GOLDEN[4]["input"])
    outs = {json.dumps(ENGINE.calculate(inp).comparable(), sort_keys=True) for _ in range(10)}
    assert len(outs) == 1
