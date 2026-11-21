"""Common interface: all implementations are interchangeable and differences are visible."""
from __future__ import annotations

import copy

from project_a.compare import build_engines, diff_table, run_all
from project_a.models import TaxInput
from project_a.tax_engine import RuleEngine

INP = TaxInput(gross_salary=1200000, age_category="below_60")


class OffByHundred:
    """Stand-in for an implementation that gets the old-regime cess wrong."""
    name = "llm_query_time"

    def calculate(self, inp):
        r = copy.deepcopy(RuleEngine().calculate(inp))
        r.implementation = self.name
        r.old.cess += 100
        return r


class Broken:
    name = "compiled_rules"

    def calculate(self, inp):
        raise RuntimeError("boom")


def test_differences_are_marked_and_errors_shown():
    results = run_all(INP, {"rules": RuleEngine(), "llm_query_time": OffByHundred(), "compiled_rules": Broken()})
    table = diff_table(results)
    cess_line = next(line for line in table.splitlines() if line.startswith("cess"))
    assert "6,400 *" in cess_line  # wrong value shown, marked, not corrected
    assert "compiled_rules: ERROR RuntimeError: boom" in table


def test_build_engines_reports_unavailable(monkeypatch):
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    engines, unavailable = build_engines(("rules", "llm_query_time"))
    assert "rules" in engines and "llm_query_time" in unavailable
