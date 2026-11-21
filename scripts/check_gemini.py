"""Verify Gemini is usable: key present, model available, structured JSON works.

    python -m scripts.check_gemini

Prints model name, latency and token counts. Never prints the key.
Exit code 0 = ready, 1 = not configured / not available.
"""
from __future__ import annotations

import logging
import sys

from shared.config import get_gemini_settings
from shared.gemini_client import GeminiClient, GeminiError

SCHEMA = {
    "type": "object",
    "properties": {"sum": {"type": "integer"}, "explanation": {"type": "string"}},
    "required": ["sum", "explanation"],
}


def main() -> int:
    logging.basicConfig(level=logging.WARNING)
    settings = get_gemini_settings()
    print(f"settings: {settings!r}")  # repr masks the key
    if not settings.has_key:
        print("NOT READY: GEMINI_API_KEY missing. cp .env.example .env and add your key.")
        return 1
    try:
        client = GeminiClient(settings)
        ok, msg = client.check_model_available()
        print(msg)
        if not ok:
            return 1
        resp = client.generate_json("What is 1250 + 3750? Answer as JSON.", SCHEMA, thinking_budget=0)
    except GeminiError as exc:
        print(f"NOT READY: {type(exc).__name__}: {exc}")
        return 1
    print(f"structured output: {resp.parsed}")
    print(f"latency {resp.latency_s * 1000:.0f} ms | tokens in={resp.input_tokens} out={resp.output_tokens} "
          f"thinking={resp.thinking_tokens} | est paid-tier cost ${resp.cost_usd() or 0:.6f}")
    if resp.parsed.get("sum") != 5000:
        print("WARNING: model returned a wrong arithmetic answer — a reminder why tax maths stays in code.")
    print("READY")
    return 0


if __name__ == "__main__":
    sys.exit(main())
