"""LLM-at-query-time engine with a fake client: prompt contents, parsing, error handling,
and that inconsistent model answers are recorded rather than corrected."""
from __future__ import annotations

import copy

import pytest

from project_a.llm_engine.engine import LLMEngineError, LLMQueryEngine, consistency_issues
from project_a.models import COMPARABLE_FIELDS, TaxInput
from project_a.tax_engine import RuleEngine
from project_a.tests.fakes import API_DOWN, FakeLLMClient

INP = TaxInput(gross_salary=1200000, age_category="below_60", section_80c=150000)


def model_answer(old_total_delta: int = 0) -> dict:
    """A well-formed answer in the response schema (values taken from the rule engine for convenience)."""
    ref = RuleEngine().calculate(INP)
    def regime(r):
        d = {f: getattr(r, f) for f in COMPARABLE_FIELDS}
        d["workings"] = [{"step": s.label, "amount": s.amount, "clause": s.clause} for s in r.steps]
        return d
    ans = {"old_regime": regime(ref.old), "new_regime": regime(ref.new), "recommended_regime": ref.recommended,
           "explanation": "new is cheaper", "relevant_provisions": ["Section 115BAC", "Section 87A"]}
    ans["old_regime"]["total_tax"] += old_total_delta
    return ans


def test_prompt_contains_provisions_and_input():
    fake = FakeLLMClient([model_answer()])
    LLMQueryEngine(client=fake).calculate(INP)
    prompt = fake.prompts[0]
    assert "Section 87A" in prompt and "115BAC(1A)" in prompt       # rule text supplied at query time
    assert '"gross_salary": 1200000' in prompt and '"section_80c": 150000' in prompt
    assert fake.kwargs[0]["temperature"] == 0.0


def test_well_formed_answer_maps_to_common_interface():
    res = LLMQueryEngine(client=FakeLLMClient([model_answer()])).calculate(INP)
    assert res.implementation == "llm_query_time"
    assert res.comparable() == RuleEngine().calculate(INP).comparable()
    assert res.meta["consistency_issues"] == [] and res.meta["input_tokens"] == 100
    assert res.old.steps and all(s.clause for s in res.old.steps)


def test_wrong_answer_is_recorded_not_corrected():
    res = LLMQueryEngine(client=FakeLLMClient([model_answer(old_total_delta=5000)])).calculate(INP)
    ref_old = RuleEngine().calculate(INP).old.total_tax
    assert res.old.total_tax == ref_old + 5000  # the model's number is kept as-is
    assert any("total_tax" in i for i in res.meta["consistency_issues"])


def test_contradictory_recommendation_flagged():
    ans = model_answer()
    ans["recommended_regime"] = "old"
    issues = consistency_issues(ans)
    assert any("contradicts" in i for i in issues)


def test_invalid_json_raises_engine_error():
    with pytest.raises(LLMEngineError) as ei:
        LLMQueryEngine(client=FakeLLMClient(["{not json"])).calculate(INP)
    assert ei.value.meta["raw_text"] == "{not json"


def test_api_error_raises_engine_error():
    with pytest.raises(LLMEngineError, match="GeminiCallFailed"):
        LLMQueryEngine(client=FakeLLMClient([API_DOWN])).calculate(INP)


def test_missing_field_raises_engine_error():
    ans = model_answer()
    del ans["new_regime"]["cess"]
    with pytest.raises(LLMEngineError, match="missing"):
        LLMQueryEngine(client=FakeLLMClient([copy.deepcopy(ans)])).calculate(INP)
