"""The 200+ case suites (both FYs): rule engine and approved compiled rules vs expected values."""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from project_a.compiled_rules.runtime import CompiledRulesEngine
from project_a.models import TaxInput
from project_a.tax_engine import RuleEngine
from project_a.testsuite.oracle import oracle

DATA = Path(__file__).resolve().parent.parent / "data"
SUITES = {fy: json.loads((DATA / f"test_cases_fy{fy.replace('-', '_')}.json").read_text())["cases"] for fy in ("2024-25", "2025-26")}


def test_suite_sizes_meet_assignment():
    assert len(SUITES["2024-25"]) >= 200 and len(SUITES["2025-26"]) >= 200


@pytest.mark.parametrize("fy", ["2024-25", "2025-26"])
def test_rule_engine_matches_every_case_every_field(fy):
    eng = RuleEngine(fy)
    bad = []
    for c in SUITES[fy]:
        r = eng.calculate(TaxInput.from_dict(c["input"]))
        for reg, exp in c["expected"].items():
            got = getattr(r, reg).comparable()
            bad += [(c["id"], reg, k) for k, v in exp.items() if got[k] != v]
    assert bad == []


@pytest.mark.parametrize("fy", ["2024-25", "2025-26"])
def test_approved_compiled_rules_match_total_tax(fy):
    eng = CompiledRulesEngine(fy)
    bad = [c["id"] for c in SUITES[fy]
           if any(getattr(eng.calculate(TaxInput.from_dict(c["input"])), reg).total_tax != e["total_tax"]
                  for reg, e in c["expected"].items())]
    assert bad == []


@pytest.mark.parametrize("fy, golden", [("2024-25", "golden_cases.json"), ("2025-26", "golden_cases_fy2025_26.json")])
def test_oracle_agrees_with_hand_worked_cases(fy, golden):
    for c in json.loads((DATA / golden).read_text())["cases"]:
        for reg, exp in c["expected"].items():
            o = oracle(c["input"], reg, fy)
            assert {k: o[k] for k in exp} == exp, c["id"]


def test_stale_fy_rules_are_silently_wrong_but_explicit_fy_fails_loudly():
    """Task 5 evidence: reusing last year's engine gives wrong answers with no error; asking for an FY that
    has no rule file raises."""
    stale = RuleEngine("2024-25")
    wrong = sum(stale.calculate(TaxInput.from_dict(c["input"])).new.total_tax != c["expected"]["new"]["total_tax"]
                for c in SUITES["2025-26"])
    assert wrong > 150
    with pytest.raises(FileNotFoundError):
        RuleEngine("2026-27")
