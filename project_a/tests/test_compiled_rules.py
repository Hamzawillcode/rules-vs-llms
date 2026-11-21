"""Compiled-rules pipeline: static safety check, validation, approval gate, hash pinning, runtime.

The modules below are tiny hand-written FIXTURES that exercise the pipeline. They are not
LLM output and not real tax logic; real generated modules come from compiler.py with a key."""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from project_a.compiled_rules import compiler, review, runtime
from project_a.compiled_rules.safety import check_source
from project_a.models import TaxInput
from project_a.tests.fakes import FakeLLMClient

FIELDS = ["hra_exemption", "standard_deduction", "house_property_loss", "gross_total_income", "deduction_80c",
          "deduction_80ccd_1b", "deduction_80d", "total_deductions", "taxable_income", "tax_on_slabs",
          "rebate_87a", "surcharge", "cess", "total_tax"]

# A fixture "rule module": zero tax for everyone. Correct only for very low incomes.
ZERO_TAX = f'''from decimal import Decimal
RULES_METADATA = {{"financial_year": "2024-25", "sources": ["fixture"]}}
def compute(inp, regime):
    out = {{k: 0 for k in {FIELDS!r}}}
    out["taxable_income"] = max(0, int(Decimal(inp["gross_salary"])) - (75000 if regime == "new" else 50000))
    out["gross_total_income"] = out["taxable_income"]
    out["standard_deduction"] = min(inp["gross_salary"], 75000 if regime == "new" else 50000)
    out["clauses"] = {{"standard_deduction": "Section 16(ia)"}}
    return out
'''
LOW_INCOME_CASES = [{"id": "low", "input": {"gross_salary": 300000, "age_category": "below_60"},
                     "expected": {"new": {"taxable_income": 225000, "total_tax": 0}}}]


@pytest.mark.parametrize("snippet, problem", [
    ("import os", "import os"),
    ("from subprocess import run", "from subprocess"),
    ("x = open('f')", "'open'"),
    ("x = eval('1')", "'eval'"),
    ("x = (1).__class__", "__class__"),
    ("while True:\n    pass", "While"),
    ("class A:\n    pass", "ClassDef"),
    ("try:\n    pass\nexcept Exception:\n    pass", "Try"),
])
def test_static_check_rejects_dangerous_code(snippet, problem):
    report = check_source(ZERO_TAX + "\n" + snippet + "\n")
    assert not report.ok and any(problem in p for p in report.problems)


def test_static_check_requires_contract():
    assert "missing top-level function compute(inp, regime)" in check_source("RULES_METADATA = {}\n").problems
    assert not check_source("def compute(x):\n    return {}\nRULES_METADATA = {}\n").ok
    assert check_source(ZERO_TAX).ok


def test_runtime_blocks_imports_even_if_static_check_were_bypassed():
    with pytest.raises(ImportError, match="blocked"):
        runtime._restricted_import("os")
    assert runtime._restricted_import("math").sqrt(4) == 2


def test_validation_reports_mismatches_against_golden_cases():
    res = review.validate_source(ZERO_TAX)  # real golden cases: zero tax is wrong for most of them
    assert res["static_ok"] and not res["ok"] and res["failed"] > 0
    g1 = next(c for c in res["cases"] if c["id"] == "G1_basic_12L")
    assert {"regime": "new", "field": "total_tax", "expected": 71500, "got": 0} in g1["mismatches"]


def test_output_contract_enforced():
    bad = ZERO_TAX.replace('out["clauses"]', 'out["total_tax"] = 1.5\n    out["clauses"]')
    res = review.validate_source(bad, LOW_INCOME_CASES)
    assert res["errors"] == 1 and "non-integer" in res["cases"][0]["error"]


def test_approval_gate_hash_pinning_and_runtime(tmp_path, monkeypatch):
    rules_dir, manifest = tmp_path / "generated", tmp_path / "approved.json"
    rules_dir.mkdir()
    path = rules_dir / "fy2024_25_fixture.py"
    path.write_text(ZERO_TAX)

    # not approved yet -> runtime refuses
    with pytest.raises(runtime.CompiledRulesError, match="no approved"):
        runtime.CompiledRulesEngine("2024-25", manifest_path=manifest, rules_dir=rules_dir)

    # failing validation -> approval refused
    with pytest.raises(runtime.CompiledRulesError, match="validation failed"):
        review.approve(path, "tester", "should fail", manifest_path=manifest)

    # passing validation (fixture cases) -> approved and pinned
    monkeypatch.setattr(review, "load_golden", lambda fy="2024-25": LOW_INCOME_CASES)
    entry = review.approve(path, "tester", "fixture only", manifest_path=manifest)
    assert entry["sha256"] == compiler.sha256_text(ZERO_TAX) and entry["reviewer"] == "tester"

    eng = runtime.CompiledRulesEngine("2024-25", manifest_path=manifest, rules_dir=rules_dir)
    res = eng.calculate(TaxInput(gross_salary=300000, age_category="below_60"))
    assert res.implementation == "compiled_rules" and res.new.taxable_income == 225000
    assert res.new.steps[1].clause == "Section 16(ia)"

    # editing the approved file breaks the hash -> refused until re-reviewed
    path.write_text(ZERO_TAX + "\n# sneaky edit\n")
    with pytest.raises(runtime.CompiledRulesError, match="hash mismatch"):
        runtime.CompiledRulesEngine("2024-25", manifest_path=manifest, rules_dir=rules_dir)


def test_compiler_saves_unreviewed_code_with_provenance(tmp_path):
    fake = FakeLLMClient([{"code": "```python\n" + ZERO_TAX + "```", "assumptions": ["none"]}])
    path = compiler.compile_rules("2024-25", client=fake, out_dir=tmp_path)
    text = path.read_text()
    assert "STATUS: UNREVIEWED" in text and "```" not in text
    meta = json.loads(path.with_suffix(".meta.json").read_text())
    assert meta["static_check"]["ok"] and len(meta["provisions_sha256"]) == 64
    assert "Section 87A" in fake.prompts[0] and "def compute(inp: dict, regime: str)" in fake.prompts[0]


def test_compiler_records_static_check_failure(tmp_path):
    fake = FakeLLMClient([{"code": "import os\n" + ZERO_TAX, "assumptions": []}])
    path = compiler.compile_rules("2024-25", client=fake, out_dir=tmp_path)
    meta = json.loads(path.with_suffix(".meta.json").read_text())
    assert not meta["static_check"]["ok"]  # saved for review, never executed
