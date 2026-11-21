"""Phase 2 parser smoke check on a few live descriptions (Phase 3 adds the 50-description suite).

    python -m project_a.parser.smoke

Writes results/phase2_parser_smoke.json: status, questions, resolved values, warnings, LLM usage.
"""
from __future__ import annotations

import json
import logging
import sys

from project_a.parser import NLParser
from shared.config import RESULTS_DIR

OUT = RESULTS_DIR / "phase2_parser_smoke.json"

EXAMPLES = {
    "brief_example": "My annual salary is 18 lakh. I pay 25,000 rent every month, have 1.5 lakh in 80C investments "
                     "and 50,000 in NPS.",
    "complete_english": "I'm 34 and work in Bengaluru. Gross salary 24 LPA, basic is 10 lakh a year and HRA 4 lakh a "
                        "year. Rent is 30k per month. PPF + ELSS 1.5L, mediclaim for me 20k, for my parents (both "
                        "above 60) 45k. No home loan.",
    "hinglish": "Bhai meri salary 1.2 lakh mahine ki hai, umar 29 saal. 80C mein dedh lakh dala hai, aur NPS mein "
                "50 hazaar. Ghar ka kiraya nahi deta, parents ke saath rehta hoon.",
    "contradictory": "I earn 15 lakh per annum. My age is 45. Actually after the hike my CTC is 17 lakh. "
                     "I invested 1 lakh in ELSS.",
    "incomplete": "What's my tax? I have a home loan and some insurance too.",
}


def main() -> int:
    logging.basicConfig(level=logging.WARNING)
    parser = NLParser()
    out = {}
    for name, text in EXAMPLES.items():
        try:
            r = parser.parse(text)
        except Exception as exc:  # noqa: BLE001
            out[name] = {"text": text, "error": f"{type(exc).__name__}: {exc}"}
            print(f"[{name}] ERROR {exc}")
            continue
        out[name] = {"text": text, "status": r.status, "values": r.values, "questions": r.questions,
                     "assumptions": r.assumptions, "warnings": r.warnings,
                     "tax_input": r.tax_input.to_dict() if r.tax_input else None,
                     "meta": {k: v for k, v in r.meta.items()}}
        print(f"[{name}] {r.status}  values={r.values}")
        for q in r.questions:
            print(f"    ? {q}")
        for w in r.warnings:
            print(f"    ! {w}")
    OUT.write_text(json.dumps(out, indent=2, default=str))
    print(f"wrote {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
