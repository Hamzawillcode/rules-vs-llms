"""Implementation B — LLM at query time.

For every request Gemini receives the provisions text (project_a/data/provisions)
plus the user's figures, and must compute both regimes itself and return JSON.

What this module deliberately does NOT do:
  * it does not correct the model's numbers (no re-computing cess, no clamping);
  * it does not retry a wrong or malformed answer until it looks right.
It only *records* internal inconsistencies (e.g. cess != 4% of tax + surcharge) in
`meta["consistency_issues"]`, so Phase 3 can measure how often the LLM is wrong
and whether those errors would be visible or silent.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path
from typing import Any

from project_a.models import COMPARABLE_FIELDS, ComparisonResult, RegimeResult, Step, TaxInput
from shared.config import LLM_MODELS
from shared.gemini_client import GeminiClient, GeminiError

log = logging.getLogger(__name__)

PROVISIONS_DIR = Path(__file__).resolve().parent.parent / "data" / "provisions"


class LLMEngineError(RuntimeError):
    """The LLM implementation could not produce a usable answer (API error or unusable output)."""

    def __init__(self, message: str, meta: dict[str, Any] | None = None):
        super().__init__(message)
        self.meta = meta or {}


_REGIME_SCHEMA = {
    "type": "object",
    "properties": {
        **{f: {"type": "integer", "description": "whole rupees"} for f in COMPARABLE_FIELDS},
        "workings": {
            "type": "array",
            "description": "one entry per calculation step, in order",
            "items": {
                "type": "object",
                "properties": {
                    "step": {"type": "string"},
                    "amount": {"type": "integer"},
                    "clause": {"type": "string", "description": "section / rule the amount comes from"},
                },
                "required": ["step", "amount", "clause"],
            },
        },
    },
    "required": [*COMPARABLE_FIELDS, "workings"],
}

RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "old_regime": _REGIME_SCHEMA,
        "new_regime": _REGIME_SCHEMA,
        "recommended_regime": {"type": "string", "enum": ["old", "new", "either"]},
        "explanation": {"type": "string"},
        "relevant_provisions": {"type": "array", "items": {"type": "string"}},
    },
    "required": ["old_regime", "new_regime", "recommended_regime", "explanation", "relevant_provisions"],
}

SYSTEM_PROMPT = """You are an Indian income-tax calculator for salaried resident individuals.
Use ONLY the provisions supplied in the prompt; do not rely on memory of other years.
Compute the tax under BOTH the old regime and the new regime, step by step.
Rules for the answer:
- All amounts are whole rupees (integers).
- A deduction or exemption that is not allowed in a regime must be 0 for that regime.
- deduction_80d is the total of self/family and parents. total_deductions is the Chapter VI-A total.
- taxable_income is total income after rounding under section 288A.
- tax_on_slabs is before rebate; rebate_87a is the rebate amount; surcharge is after marginal relief;
  cess is the health and education cess; total_tax is the final amount payable after section 288B rounding.
- Cite the section or rule for every step in `workings`.
- recommended_regime is the regime with the lower total_tax ('either' if equal)."""

FIELD_GLOSSARY = """Input field meanings (annual amounts in rupees):
gross_salary: total salary including HRA; age_category: below_60 / 60_to_79 / 80_plus;
basic_salary: basic + DA (salary for the HRA rule); hra_received: HRA from employer; rent_paid: rent paid in the year;
metro_city: rented house is in Delhi/Mumbai/Kolkata/Chennai; section_80c: 80C payments; section_80ccd_1b: own extra NPS;
health_insurance_self: 80D premium for self/spouse/children; health_insurance_parents: 80D premium for parents;
parents_senior_citizen: a covered parent is 60+; home_loan_interest: interest on loan for a self-occupied house."""


def load_provisions(fy: str = "2024-25") -> str:
    path = PROVISIONS_DIR / f"fy{fy.replace('-', '_')}.md"
    return path.read_text()


def build_prompt(provisions: str, inp: TaxInput) -> str:
    return (f"PROVISIONS:\n{provisions}\n\n{FIELD_GLOSSARY}\n\n"
            f"TAXPAYER (JSON):\n{json.dumps(inp.to_dict(), indent=2)}\n\n"
            "Compute the tax under both regimes and return the JSON object.")


def consistency_issues(data: dict[str, Any]) -> list[str]:
    """Internal-arithmetic checks on the model's own numbers. Recorded, never applied."""
    issues = []
    for regime in ("old", "new"):
        r = data[f"{regime}_regime"]
        net = r["tax_on_slabs"] - r["rebate_87a"] + r["surcharge"]
        if abs(r["cess"] - round(net * 0.04)) > 1:
            issues.append(f"{regime}: cess {r['cess']} != 4% of {net}")
        if abs(r["total_tax"] - (net + r["cess"])) > 10:
            issues.append(f"{regime}: total_tax {r['total_tax']} != tax-rebate+surcharge+cess {net + r['cess']}")
        if r["rebate_87a"] > r["tax_on_slabs"]:
            issues.append(f"{regime}: rebate exceeds tax")
        if min(r[f] for f in COMPARABLE_FIELDS) < 0:
            issues.append(f"{regime}: negative amount")
    old_t, new_t = data["old_regime"]["total_tax"], data["new_regime"]["total_tax"]
    expected_rec = "either" if old_t == new_t else ("old" if old_t < new_t else "new")
    if data["recommended_regime"] != expected_rec:
        issues.append(f"recommendation '{data['recommended_regime']}' contradicts its own totals ({old_t} vs {new_t})")
    return issues


def _to_regime_result(regime: str, r: dict[str, Any]) -> RegimeResult:
    res = RegimeResult(regime=regime, **{f: int(r[f]) for f in COMPARABLE_FIELDS})
    res.steps = [Step(key=w["step"], label=w["step"], amount=int(w["amount"]), clause=w["clause"])
                 for w in r.get("workings", [])]
    return res


class LLMQueryEngine:
    name = "llm_query_time"

    def __init__(self, client: GeminiClient | None = None, fy: str = "2024-25", thinking_budget: int | None = None):
        self.client = client or GeminiClient(model=LLM_MODELS["tax_query"], purpose="project_a")
        self.fy = fy
        self.provisions = load_provisions(fy)
        self.thinking_budget = thinking_budget  # None = model default (dynamic thinking)

    def calculate(self, inp: TaxInput, cache_tag: str = "") -> ComparisonResult:
        """cache_tag distinguishes deliberate repeats (determinism test) from cache replays."""
        prompt = build_prompt(self.provisions, inp)
        try:
            resp = self.client.generate_json(prompt, RESPONSE_SCHEMA, system=SYSTEM_PROMPT, temperature=0.0,
                                             thinking_budget=self.thinking_budget, cache_tag=cache_tag)
        except GeminiError as exc:
            log.warning("LLM engine call failed: %s", exc)
            raise LLMEngineError(f"{type(exc).__name__}: {exc}",
                                 meta={"raw_text": getattr(exc, "raw_text", None)}) from exc

        data = resp.parsed
        meta = {
            "fy": self.fy, "model": resp.model, "latency_s": resp.latency_s, "attempts": resp.attempts,
            "input_tokens": resp.input_tokens, "output_tokens": resp.output_tokens,
            "thinking_tokens": resp.thinking_tokens, "est_cost_usd": resp.cost_usd(),
            "ref_cost_usd": resp.reference_cost_usd(), "replayed": resp.replayed, "raw": data,
        }
        try:
            old = _to_regime_result("old", data["old_regime"])
            new = _to_regime_result("new", data["new_regime"])
            meta["consistency_issues"] = consistency_issues(data)
        except (KeyError, TypeError, ValueError) as exc:  # schema violated despite constrained decoding
            raise LLMEngineError(f"response missing/invalid field: {exc}", meta=meta) from exc
        if meta["consistency_issues"]:
            log.info("LLM answer has %d internal inconsistencies", len(meta["consistency_issues"]))
        savings = abs(old.total_tax - new.total_tax)
        meta["relevant_provisions"] = data.get("relevant_provisions", [])
        return ComparisonResult(self.name, old, new, data["recommended_regime"], savings,
                                data.get("explanation", ""), meta=meta)
