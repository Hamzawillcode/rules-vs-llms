"""Deterministic parsing of Indian money expressions — used to VERIFY what the LLM extracted.

    parse_amounts("1.5 lakh in 80C")           -> [150000]
    parse_amounts("CTC 18 LPA")                 -> [1800000]
    parse_amounts("rent 25k per month")         -> [25000]
    parse_amounts("18,00,000")                  -> [1800000]
    parse_amounts("dedh lakh")                  -> [150000]
    parse_amounts("12 lakh 50 thousand")        -> [1200000, 50000, 1250000]  (adjacent amounts also summed)

This is not the main extractor (the LLM handles phrasing variety); it is a cheap
rule that catches the LLM reporting a number that is not in its own evidence quote.
"""
from __future__ import annotations

import re

UNITS = {
    "crore": 10_000_000, "crores": 10_000_000, "cr": 10_000_000,
    "lakh": 100_000, "lakhs": 100_000, "lac": 100_000, "lacs": 100_000, "l": 100_000, "lpa": 100_000,
    "k": 1_000, "thousand": 1_000, "hazaar": 1_000, "hazar": 1_000, "hajar": 1_000,
}
# Hinglish fraction words that precede a unit: "dedh lakh" = 1.5 lakh, "dhai lakh" = 2.5 lakh
WORD_NUMBERS = {"dedh": 1.5, "dhai": 2.5, "dhaai": 2.5, "ek": 1, "do": 2, "teen": 3, "char": 4, "paanch": 5, "das": 10}

_NUM = r"(\d{1,3}(?:,\d{2,3})+(?:\.\d+)?|\d+(?:\.\d+)?)"
_UNIT = r"(crores?|cr|lakhs?|lacs?|lpa|l|k|thousand|haza+r|hajar)?"
AMOUNT_RE = re.compile(rf"(?:rs\.?|inr|₹)?\s*{_NUM}\s*{_UNIT}\b", re.IGNORECASE)
WORD_RE = re.compile(r"\b(saade|sade)?\s*(" + "|".join(WORD_NUMBERS) + r")\s+(crores?|cr|lakhs?|lacs?|thousand|haza+r|hajar)\b",
                     re.IGNORECASE)


def _unit_value(unit: str | None) -> int:
    if not unit:
        return 1
    u = unit.lower()
    if u.startswith("haza") or u == "hajar":
        return 1_000
    return UNITS.get(u, 1)


def parse_amounts(text: str) -> list[int]:
    """All rupee amounts found in `text`, in order, plus sums of adjacent pairs."""
    found: list[tuple[int, int]] = []  # (position, value)
    for m in AMOUNT_RE.finditer(text):
        num = float(m.group(1).replace(",", ""))
        found.append((m.start(), round(num * _unit_value(m.group(2)))))
    for m in WORD_RE.finditer(text):
        base = WORD_NUMBERS[m.group(2).lower()] + (0.5 if m.group(1) else 0)
        found.append((m.start(), round(base * _unit_value(m.group(3)))))
    found.sort()
    values = [v for _, v in found]
    sums = [a + b for a, b in zip(values, values[1:]) if a > b > 0]  # "12 lakh 50 thousand"
    return values + sums


def contains_amount(text: str, value: float) -> bool:
    return any(abs(v - value) < 0.5 for v in parse_amounts(text))
