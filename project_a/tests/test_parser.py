"""Plain-language parser: deterministic amount parsing, and the Python rules that decide between
a complete TaxInput and a clarifying question. Extractions below are canned (what an LLM might return)."""
from __future__ import annotations

import pytest

from project_a.models import AgeCategory
from project_a.parser import NLParser, interpret, parse_amounts
from project_a.tests.fakes import FakeLLMClient


def fact(field, number=None, period="not_applicable", evidence="", flag=None, text=None):
    d = {"field": field, "period": period, "evidence": evidence}
    if number is not None:
        d["number"] = number
    if flag is not None:
        d["flag"] = flag
    if text is not None:
        d["text"] = text
    return d


def ext(*facts, unquantified=()):
    return {"facts": list(facts), "unquantified_mentions": list(unquantified)}


@pytest.mark.parametrize("text, expected", [
    ("18 lakh", 1800000), ("1.5 lakh in 80C", 150000), ("1.5L", 150000), ("CTC 18 LPA", 1800000),
    ("25k per month", 25000), ("18,00,000", 1800000), ("Rs. 50,000", 50000), ("2 crore", 20000000),
    ("dedh lakh", 150000), ("dhai lakh", 250000), ("50 hazaar", 50000), ("12 lakh 50 thousand", 1250000),
])
def test_parse_amounts(text, expected):
    assert expected in parse_amounts(text)


def test_complete_description_with_monthly_rent_annualised_in_python():
    text = "I am 30, salary 18 lakh per year, basic 9 lakh, HRA 3.6 lakh. I pay 25,000 rent every month in Mumbai."
    r = interpret(text, ext(
        fact("age", 30, evidence="I am 30"),
        fact("gross_salary", 1800000, "annual", "salary 18 lakh per year"),
        fact("basic_salary", 900000, "annual", "basic 9 lakh"),
        fact("hra_received", 360000, "annual", "HRA 3.6 lakh"),
        fact("rent_paid", 25000, "monthly", "25,000 rent every month"),
        fact("city", text="Mumbai", evidence="in Mumbai"),
    ))
    # basic and HRA have period 'annual' via the canned extraction above
    assert r.complete, r.questions
    ti = r.tax_input
    assert ti.rent_paid == 300000 and ti.metro_city is True and ti.age_category is AgeCategory.BELOW_60
    assert any("not claimed" in a for a in r.assumptions)


def test_missing_salary_and_age_ask_questions():
    r = interpret("I invest 1.5 lakh in PPF", ext(fact("section_80c", 150000, "annual", "1.5 lakh in PPF")))
    assert not r.complete and r.tax_input is None
    assert any("total annual salary" in q for q in r.questions)
    assert any("age" in q for q in r.questions)


def test_contradictory_salary_asks_instead_of_choosing():
    text = "My salary is 12 lakh. Actually my package is 15 LPA. I'm 40."
    r = interpret(text, ext(fact("gross_salary", 1200000, "annual", "My salary is 12 lakh"),
                            fact("gross_salary", 1500000, "annual", "my package is 15 LPA"),
                            fact("age", 40, evidence="I'm 40")))
    assert not r.complete and any("different values" in q for q in r.questions)
    assert "gross_salary" not in r.values  # neither value is picked


def test_unspecified_period_for_salary_asks():
    r = interpret("salary 90000, age 28", ext(fact("gross_salary", 90000, "unspecified", "salary 90000"),
                                               fact("age", 28, evidence="age 28")))
    assert any("per month or per year" in q for q in r.questions)


def test_explicit_zero_needs_no_period():
    # regression from the live Hinglish smoke run: "kiraya nahi deta" -> rent 0 with period unspecified
    text = "salary 12 lakh saal ka, umar 29 saal, ghar ka kiraya nahi deta"
    r = interpret(text, ext(fact("gross_salary", 1200000, "annual", "salary 12 lakh saal ka"),
                            fact("age", 29, evidence="umar 29 saal"),
                            fact("rent_paid", 0, "unspecified", "ghar ka kiraya nahi deta")))
    assert r.complete, r.questions
    assert r.tax_input.rent_paid == 0


def test_hallucinated_evidence_is_discarded():
    r = interpret("salary 10 lakh, age 30", ext(fact("gross_salary", 1000000, "annual", "salary 10 lakh"),
                                                 fact("age", 30, evidence="age 30"),
                                                 fact("section_80c", 150000, "annual", "80C of 1.5 lakh")))
    assert r.complete and r.tax_input.section_80c == 0
    assert any("not found in the text" in w for w in r.warnings)


def test_number_not_in_its_own_evidence_triggers_question():
    r = interpret("salary 10 lakh, age 30", ext(fact("gross_salary", 1200000, "annual", "salary 10 lakh"),
                                                 fact("age", 30, evidence="age 30")))
    assert not r.complete and any("could not read" in q for q in r.questions)


def test_rent_requires_hra_basic_and_city():
    r = interpret("salary 12 lakh, age 30, rent 20k monthly", ext(
        fact("gross_salary", 1200000, "annual", "salary 12 lakh"), fact("age", 30, evidence="age 30"),
        fact("rent_paid", 20000, "monthly", "rent 20k monthly")))
    qs = " ".join(r.questions)
    assert "HRA" in qs and "basic salary" in qs and "city" in qs


def test_non_metro_city_is_a_fact_not_a_guess():
    text = "salary 12 lakh, age 30, basic 6 lakh, HRA 2 lakh, rent 15k per month in Pune"
    r = interpret(text, ext(
        fact("gross_salary", 1200000, "annual", "salary 12 lakh"), fact("age", 30, evidence="age 30"),
        fact("basic_salary", 600000, "annual", "basic 6 lakh"), fact("hra_received", 200000, "annual", "HRA 2 lakh"),
        fact("rent_paid", 15000, "monthly", "rent 15k per month"), fact("city", text="Pune", evidence="in Pune")))
    assert r.complete and r.tax_input.metro_city is False


def test_parents_insurance_needs_parents_age():
    r = interpret("salary 12 lakh, age 30, parents mediclaim 30k", ext(
        fact("gross_salary", 1200000, "annual", "salary 12 lakh"), fact("age", 30, evidence="age 30"),
        fact("health_insurance_parents", 30000, "annual", "parents mediclaim 30k")))
    assert any("parents 60 or older" in q for q in r.questions)


def test_unquantified_mention_asks_for_amount():
    r = interpret("salary 12 lakh, age 30, I also have a home loan", ext(
        fact("gross_salary", 1200000, "annual", "salary 12 lakh"), fact("age", 30, evidence="age 30"),
        unquantified=[{"field": "home_loan_interest", "evidence": "I also have a home loan"}]))
    assert any("home-loan interest" in q for q in r.questions)


def test_inconsistent_figures_become_a_question():
    r = interpret("salary 5 lakh, basic 8 lakh, age 30", ext(
        fact("gross_salary", 500000, "annual", "salary 5 lakh"), fact("basic_salary", 800000, "annual", "basic 8 lakh"),
        fact("age", 30, evidence="age 30")))
    assert not r.complete and any("do not add up" in q for q in r.questions)


def test_senior_flag_without_age_asks_which_band():
    r = interpret("pension-like salary 6 lakh, I am a senior citizen", ext(
        fact("gross_salary", 600000, "annual", "salary 6 lakh"),
        fact("is_senior_citizen", flag=True, evidence="I am a senior citizen")))
    assert any("between 60 and 79" in q for q in r.questions)


def test_nlparser_end_to_end_with_fake_llm_hinglish():
    text = "Meri salary 1.5 lakh mahine ki hai, umar 32 saal, 80C mein dedh lakh dala hai"
    fake = FakeLLMClient([ext(fact("gross_salary", 150000, "monthly", "salary 1.5 lakh mahine ki"),
                              fact("age", 32, evidence="umar 32 saal"),
                              fact("section_80c", 150000, "annual", "80C mein dedh lakh"))])
    r = NLParser(client=fake).parse(text)
    assert r.complete and r.tax_input.gross_salary == 1800000 and r.tax_input.section_80c == 150000
    assert fake.kwargs[0]["thinking_budget"] == 0 and r.meta["input_tokens"] == 100


def test_empty_text_asks_without_calling_llm():
    fake = FakeLLMClient([])
    r = NLParser(client=fake).parse("   ")
    assert not r.complete and not fake.prompts


def test_separate_items_are_summed_in_python_not_treated_as_conflict():
    text = "age 57; salary Rs 22,50,000 per annum; PPF Rs 1,00,000; life insurance premium Rs 40,000"
    r = interpret(text, ext(fact("age", 57, evidence="age 57"),
                            fact("gross_salary", 2250000, "annual", "salary Rs 22,50,000 per annum"),
                            {**fact("section_80c", 100000, "annual", "PPF Rs 1,00,000"), "combine": "sum"},
                            {**fact("section_80c", 40000, "annual", "life insurance premium Rs 40,000"), "combine": "sum"}))
    assert r.complete and r.tax_input.section_80c == 140000


def test_negated_mention_means_zero_not_a_question():
    r = interpret("age 38, salary 8 lakh yearly, no rent no loan", ext(
        fact("age", 38, evidence="age 38"), fact("gross_salary", 800000, "annual", "salary 8 lakh yearly"),
        unquantified=[{"field": "rent_paid", "evidence": "no rent"}, {"field": "home_loan_interest", "evidence": "no loan"}]))
    assert r.complete and r.tax_input.rent_paid == 0 and r.tax_input.home_loan_interest == 0
    r2 = interpret("salary 8 lakh yearly, age 38, I also have a home loan", ext(
        fact("age", 38, evidence="age 38"), fact("gross_salary", 800000, "annual", "salary 8 lakh yearly"),
        unquantified=[{"field": "home_loan_interest", "evidence": "I also have a home loan"}]))
    assert not r2.complete  # a non-negated mention still asks
