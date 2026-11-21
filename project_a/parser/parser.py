"""Plain language -> TaxInput, or a clarifying question. Hybrid by design:

  LLM (Gemini)  : read messy English / Hinglish and list the facts it sees, each
                  with a verbatim evidence quote. It never annualises, never fills gaps.
  Python rules  : everything that must be exact or auditable —
                  * evidence quote must really occur in the text (anti-hallucination)
                  * the number must appear in its own quote (parse_amounts)
                  * monthly -> annual conversion (x12)
                  * contradictions (two different values for one field)
                  * which information is missing, and the clarifying question to ask
                  * city -> metro mapping, age -> age category, input validation

`interpret()` is pure Python and fully testable offline; `NLParser.parse()` adds the LLM call.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any

from project_a.models import AgeCategory, InputError, TaxInput
from project_a.parser.amounts import contains_amount, parse_amounts
from shared.config import LLM_MODELS
from shared.gemini_client import GeminiClient, GeminiError

log = logging.getLogger(__name__)

MONEY_FIELDS = ("gross_salary", "basic_salary", "hra_received", "rent_paid", "section_80c", "section_80ccd_1b",
                "health_insurance_self", "health_insurance_parents", "home_loan_interest")
PERIODIC_FIELDS = ("gross_salary", "basic_salary", "hra_received", "rent_paid")  # commonly quoted monthly
FLAG_FIELDS = ("metro_city", "parents_senior_citizen", "is_senior_citizen")
FIELDS = (*MONEY_FIELDS, "age", "city", *FLAG_FIELDS)
NEGATION_RE = re.compile(r"\b(?:no|not|none|nil|zero|without|don'?t|do not|nahi|nahin|nai)\b", re.I)
METRO_CITIES = {"delhi", "new delhi", "mumbai", "bombay", "kolkata", "calcutta", "chennai", "madras"}

LABELS = {
    "gross_salary": "total annual salary", "basic_salary": "basic salary (plus DA)", "hra_received": "HRA received",
    "rent_paid": "rent paid", "section_80c": "80C investments", "section_80ccd_1b": "own NPS contribution (80CCD(1B))",
    "health_insurance_self": "health-insurance premium for yourself/family",
    "health_insurance_parents": "health-insurance premium for your parents",
    "home_loan_interest": "home-loan interest", "age": "age", "city": "city",
}

EXTRACTION_SCHEMA = {
    "type": "object",
    "properties": {
        "facts": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "field": {"type": "string", "enum": list(FIELDS)},
                    "number": {"type": "number", "description": "the number exactly as stated, in rupees (or years for age)"},
                    "flag": {"type": "boolean"},
                    "text": {"type": "string", "description": "for city only"},
                    "period": {"type": "string", "enum": ["annual", "monthly", "unspecified", "not_applicable"]},
                    "combine": {"type": "string", "enum": ["single", "sum"],
                                "description": "'sum' if this is one of several separate items that add up to the field"},
                    "evidence": {"type": "string", "description": "exact quote from the user's text"},
                },
                "required": ["field", "period", "evidence"],
            },
        },
        "unquantified_mentions": {
            "type": "array",
            "items": {"type": "object",
                      "properties": {"field": {"type": "string", "enum": list(FIELDS)}, "evidence": {"type": "string"}},
                      "required": ["field", "evidence"]},
        },
    },
    "required": ["facts", "unquantified_mentions"],
}

EXTRACTION_PROMPT = """Extract tax-relevant FACTS from a salaried Indian taxpayer's description.
The text may be English, Hinglish or informal, and may be incomplete or contradictory.

Rules:
- Only report what the text states. NEVER infer, estimate or fill in a value that is not stated.
- `evidence` must be an exact substring of the text (copy it verbatim, keep the user's spelling).
- `number`: the amount converted to rupees from lakh/crore/k words (e.g. "18 lakh" -> 1800000, "1.5L" -> 150000,
  "25k" -> 25000, "dedh lakh" -> 150000), but do NOT convert monthly to annual — report it with period "monthly".
- `period`: "monthly" for per month / pm / mahina / mahine ka; "annual" for per year / p.a. / LPA / saal ka / CTC / package;
  "unspecified" if the text does not say; "not_applicable" for age, city and true/false flags.
- If the same thing is stated twice with different values (a restatement or correction), output BOTH facts with
  combine "single" (do not choose). If the text lists SEPARATE items that together make up one field (e.g. PPF and
  LIC premium both count for section_80c), output each item as its own fact with combine "sum" (do not add them up).
- If something is mentioned without an amount (e.g. "I also pay rent", "I have health insurance"), put it in
  unquantified_mentions instead of facts.
Field guide: gross_salary = total salary / CTC / package / tankhwah; basic_salary = basic (+DA);
hra_received = HRA from employer; rent_paid = rent / kiraya; section_80c = 80C, PPF, ELSS, LIC, EPF, tuition;
section_80ccd_1b = own NPS contribution; health_insurance_self = mediclaim/health insurance for self/spouse/kids;
health_insurance_parents = health insurance for parents; parents_senior_citizen = parents are 60+ (flag);
home_loan_interest = interest on home loan for a house the person lives in; age = age in years;
is_senior_citizen = says they are a senior citizen (flag); city = city where they live/rent (text);
metro_city = says they live in a metro (flag)."""


@dataclass
class ParseResult:
    status: str  # "complete" | "needs_clarification"
    tax_input: TaxInput | None
    values: dict[str, Any]  # resolved annual values (only what was established)
    questions: list[str] = field(default_factory=list)
    assumptions: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    @property
    def complete(self) -> bool:
        return self.status == "complete"


def _norm(s: str) -> str:
    return re.sub(r"\s+", " ", s.lower().replace("’", "'")).strip(" \"'.,")


# ------------------------------------------------------------------ pure-Python interpretation
def interpret(text: str, extraction: dict[str, Any], negation_rule: bool = True) -> ParseResult:
    """negation_rule=False reproduces parser v1 (before error analysis)."""
    norm_text = _norm(text)
    questions: list[str] = []
    assumptions: list[str] = []
    warnings: list[str] = []
    candidates: dict[str, list[tuple[Any, str]]] = {}  # field -> [(annual value, evidence)]
    parts: dict[str, list[tuple[int, str]]] = {}  # separate items that add up to one field (summed in Python)

    for fact in extraction.get("facts", []):
        f, ev = fact.get("field"), fact.get("evidence") or ""
        if f not in FIELDS:
            warnings.append(f"ignored unknown field {f!r}")
            continue
        if not ev or _norm(ev) not in norm_text:
            warnings.append(f"{f}: evidence {ev!r} not found in the text - fact discarded")
            continue

        if f in MONEY_FIELDS or f == "age":
            num = fact.get("number")
            if num is None:
                warnings.append(f"{f}: no number given - treated as unquantified")
                questions.append(f"You mentioned your {LABELS[f]} but not the amount. How much is it?")
                continue
            if f in MONEY_FIELDS and parse_amounts(ev) and not contains_amount(ev, num):
                warnings.append(f"{f}: extracted {num:,.0f} does not match the amounts in '{ev}'")
                questions.append(f"I could not read your {LABELS[f]} reliably from '{ev}'. What is the exact amount?")
                continue
            if f == "age":
                candidates.setdefault(f, []).append((int(num), ev))
                continue
            period = fact.get("period", "unspecified")
            if num == 0:  # "I don't pay rent": zero is zero per month or per year
                value = 0
            elif period == "monthly":
                value = round(num * 12)
            elif period == "annual":
                value = round(num)
            elif f in PERIODIC_FIELDS:
                questions.append(f"Is your {LABELS[f]} of Rs {num:,.0f} per month or per year?")
                continue
            else:  # deductions are annual by nature (statutory limits are per year)
                value = round(num)
                assumptions.append(f"{LABELS[f]} of Rs {value:,} read as an annual amount")
            if fact.get("combine") == "sum":
                parts.setdefault(f, []).append((value, ev))
            else:
                candidates.setdefault(f, []).append((value, ev))
        elif f == "city":
            city = (fact.get("text") or "").strip()
            if city:
                candidates.setdefault("metro_city", []).append((_norm(city) in METRO_CITIES, ev))
                candidates.setdefault("city", []).append((city, ev))
        else:  # flags
            if fact.get("flag") is None:
                continue
            candidates.setdefault(f, []).append((bool(fact["flag"]), ev))

    for f, items in parts.items():  # Python does the addition, with each item's evidence kept
        candidates.setdefault(f, []).append((sum(v for v, _ in items), " + ".join(ev for _, ev in items)))
        assumptions.append(f"{LABELS[f]}: added {len(items)} items = Rs {sum(v for v, _ in items):,}")

    for m in extraction.get("unquantified_mentions", []):
        f = m.get("field")
        if f in LABELS and f not in candidates and _norm(m.get("evidence", "")) in norm_text:
            if negation_rule and f in MONEY_FIELDS and NEGATION_RE.search(m.get("evidence", "")):  # "no rent", "kiraya nahi deta"
                candidates[f] = [(0, m["evidence"])]
                assumptions.append(f"{LABELS[f]}: stated as none ('{m['evidence']}') -> Rs 0")
                continue
            questions.append(f"You mentioned your {LABELS[f]} ('{m['evidence']}'). How much is it per year?")

    # contradictions: more than one distinct value for a field
    values: dict[str, Any] = {}
    for f, cands in candidates.items():
        distinct = {v for v, _ in cands}
        if len(distinct) > 1:
            shown = " vs ".join(f"'{ev}'" for _, ev in cands)
            questions.append(f"Your description gives different values for {LABELS.get(f, f)} ({shown}). Which one is correct?")
        else:
            values[f] = cands[0][0]

    # age -> category
    age_cat: AgeCategory | None = None
    if "age" in values:
        try:
            age_cat = AgeCategory.from_age(values["age"])
        except InputError as exc:
            questions.append(f"{exc}. What is your age?")
    elif "age" not in candidates:
        if values.get("is_senior_citizen"):
            questions.append("You said you are a senior citizen. Are you between 60 and 79, or 80 or older?")
        else:
            questions.append("What is your age? (It changes the old-regime slabs and the 80D limit.)")

    # dependencies that make information conditionally required
    if "gross_salary" not in candidates:
        questions.append("What is your total annual salary (gross, before tax)?")
    if values.get("rent_paid", 0) > 0:
        for f, q in (("hra_received", "Does your salary include HRA? If yes, how much HRA do you receive per year?"),
                     ("basic_salary", "What is your basic salary (plus DA) per year? It is needed for the HRA exemption."),
                     ("metro_city", "Which city do you rent in? (Delhi, Mumbai, Kolkata and Chennai get a higher HRA limit.)")):
            if f not in candidates:
                questions.append(q)
    elif values.get("hra_received", 0) > 0 and "rent_paid" not in candidates:
        questions.append("You receive HRA. Do you pay rent? If yes, how much per year?")
    if values.get("health_insurance_parents", 0) > 0 and "parents_senior_citizen" not in candidates:
        questions.append("Is either of your parents 60 or older? (It raises the 80D limit for parents to Rs 50,000.)")

    # de-duplicate questions, keep order
    questions = list(dict.fromkeys(questions))
    if questions:
        return ParseResult("needs_clarification", None, values, questions, assumptions, warnings)

    not_mentioned = [LABELS[f] for f in MONEY_FIELDS if f not in values and f != "gross_salary"]
    if not_mentioned:
        assumptions.append("Not mentioned, so treated as not claimed (Rs 0): " + ", ".join(not_mentioned))
    kwargs = {f: values.get(f, 0) for f in MONEY_FIELDS}
    kwargs.update(age_category=age_cat, metro_city=bool(values.get("metro_city", False)),
                  parents_senior_citizen=bool(values.get("parents_senior_citizen", False)))
    try:
        tax_input = TaxInput(**kwargs)
    except InputError as exc:  # e.g. basic > gross: the description is inconsistent
        return ParseResult("needs_clarification", None, values,
                           [f"The figures do not add up: {exc}. Could you check them?"], assumptions, warnings)
    return ParseResult("complete", tax_input, values, [], assumptions, warnings)


# ------------------------------------------------------------------ LLM front end
class NLParser:
    def __init__(self, client: GeminiClient | None = None, thinking_budget: int | None = 0):
        self.client = client or GeminiClient(model=LLM_MODELS["parser"], purpose="project_a")
        self.thinking_budget = thinking_budget  # extraction is easy; no hidden reasoning tokens by default

    def extract(self, text: str) -> tuple[dict[str, Any], dict[str, Any]]:
        resp = self.client.generate_json(f"{EXTRACTION_PROMPT}\n\nTEXT:\n{text}", EXTRACTION_SCHEMA,
                                         temperature=0.0, thinking_budget=self.thinking_budget)
        return resp.parsed, _usage(resp)

    def parse(self, text: str) -> ParseResult:
        if not text or not text.strip():
            return ParseResult("needs_clarification", None, {}, ["Please describe your salary and deductions."])
        try:
            extraction, meta = self.extract(text)
        except GeminiError as exc:
            log.warning("extraction failed: %s", exc)
            raise
        result = interpret(text, extraction)
        result.meta = {**meta, "extraction": extraction}
        return result


def _usage(resp) -> dict[str, Any]:
    return {"latency_s": resp.latency_s, "input_tokens": resp.input_tokens, "output_tokens": resp.output_tokens,
            "thinking_tokens": resp.thinking_tokens, "est_cost_usd": resp.cost_usd(),
            "ref_cost_usd": resp.reference_cost_usd(), "model": resp.model, "replayed": resp.replayed}


BATCH_SCHEMA = {
    "type": "object",
    "properties": {"results": {"type": "array", "items": {
        "type": "object",
        "properties": {"index": {"type": "integer"}, **EXTRACTION_SCHEMA["properties"]},
        "required": ["index", "facts", "unquantified_mentions"]}}},
    "required": ["results"],
}


def parse_batch(parser: NLParser, texts: list[str], negation_rule: bool = True) -> list[ParseResult]:
    """Quota-saving mode: extract several descriptions in ONE call (same rules, same Python checks).
    Each description is still interpreted independently. Usage is split evenly across the batch."""
    numbered = "\n\n".join(f"[{i}] {t}" for i, t in enumerate(texts))
    resp = parser.client.generate_json(
        f"{EXTRACTION_PROMPT}\n\nThere are {len(texts)} independent descriptions, numbered [0]..[{len(texts) - 1}]. "
        f"Return one result per description with its index. Evidence must come from that description only.\n\n"
        f"TEXTS:\n{numbered}", BATCH_SCHEMA, temperature=0.0, thinking_budget=parser.thinking_budget)
    by_index = {r.get("index"): r for r in resp.parsed.get("results", [])}
    usage = _usage(resp)
    out = []
    for i, text in enumerate(texts):
        ext = by_index.get(i)
        if ext is None:
            r = ParseResult("needs_clarification", None, {}, ["(model returned no extraction for this description)"],
                            warnings=["missing from batch output"])
        else:
            r = interpret(text, ext, negation_rule)
        r.meta = {**usage, "batch_size": len(texts), "extraction": ext}
        out.append(r)
    return out
