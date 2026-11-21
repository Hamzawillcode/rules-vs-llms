"""Central configuration: paths, environment variables and pricing assumptions.

Everything that varies between machines (API keys, model name, rate limits)
comes from environment variables, loaded from a git-ignored `.env` file.
Nothing secret is ever hard-coded or printed.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

# ---------------------------------------------------------------- paths
REPO_ROOT = Path(__file__).resolve().parent.parent
RESULTS_DIR = REPO_ROOT / "results"
CACHE_DIR = REPO_ROOT / ".cache"
PROJECT_A_DATA = REPO_ROOT / "project_a" / "data"
PROJECT_B_DATA = REPO_ROOT / "project_b" / "data"
NYC311_RAW_DIR = PROJECT_B_DATA / "raw" / "nyc311_2023"
NYC311_PARQUET = PROJECT_B_DATA / "nyc311_2023.parquet"
NYC311_MANIFEST = PROJECT_B_DATA / "nyc311_2023_manifest.json"

# Load .env once, at import. override=False: a real environment variable wins.
load_dotenv(REPO_ROOT / ".env", override=False)

# ---------------------------------------------------------------- reproducibility
RANDOM_SEED = 42

# ---------------------------------------------------------------- Gemini pricing
# Used ONLY to report a "paid-tier equivalent" cost per 1,000 requests / per
# million rows. On the free tier the actual cash cost is $0, but free-tier quota
# is itself a scarce resource, so we report what the same traffic would cost.
# Source: https://ai.google.dev/gemini-api/docs/pricing (Standard, paid tier,
# text input). These are ASSUMPTIONS to re-check before quoting them — results
# files must label any cost derived from them as an estimate.
GEMINI_PRICES_USD_PER_1M_TOKENS: dict[str, dict[str, float]] = {
    "gemini-2.5-flash": {"input": 0.30, "output": 2.50},
    "gemini-2.5-flash-lite": {"input": 0.10, "output": 0.40},
    "gemini-2.5-pro": {"input": 1.25, "output": 10.00},
}


# Price used ONLY for "reference cost" estimates of models without a published price in the
# table above (e.g. the 3.x previews used here): cost if the same tokens were billed at
# gemini-2.5-flash list prices. Always labelled as a reference estimate in results.
REFERENCE_PRICE_MODEL = "gemini-2.5-flash"

# Which model does which job. Each model has its own free-tier daily quota.
LLM_MODELS = {
    "tax_query": "gemini-3-flash-preview",      # Project A, implementation B (LLM at query time)
    "parser": "gemini-3.1-flash-lite",          # Project A, plain-language parser
    "compiler": "gemini-3.5-flash",             # Project A, implementation C (compile FY 2025-26)
    "dq_review": "gemini-3.5-flash-lite",       # Project B, LLM review (RESERVED for Project B)
    "dq_review_backup": "gemma-4-31b-it",       # Project B backup (RESERVED for Project B)
    "dq_review_eval": "gemma-4-31b-it",         # Project B detector evaluation (3.5-flash-lite budget lost to 400s)
}

# Hard daily caps on LIVE calls per (purpose, model). Anything not listed gets 0.
# Caps sit below the assumed ~20/day free-tier limit so a stray run cannot exhaust a model,
# and Project B's models appear ONLY under project_b, so Project A can never spend them.
LLM_DAILY_BUDGET: dict[str, dict[str, int]] = {
    "project_a": {"gemini-3-flash-preview": 18, "gemini-3.1-flash-lite": 18, "gemini-3.5-flash": 6},
    "project_b": {"gemini-3.5-flash-lite": 18, "gemma-4-31b-it": 18},
}


@dataclass(frozen=True)
class GeminiSettings:
    api_key: str | None
    model: str
    rpm: int  # client-side throttle, requests per minute
    api_version: str = "v1beta"  # JSON mode needs v1beta (v1 rejects response schemas)
    timeout_s: float = 240.0  # per-request timeout; a timed-out request is retried as a network error

    @property
    def has_key(self) -> bool:
        return bool(self.api_key)

    def __repr__(self) -> str:  # never leak the key through logging / tracebacks
        masked = "set" if self.api_key else "missing"
        return f"GeminiSettings(api_key=<{masked}>, model={self.model!r}, rpm={self.rpm}, api_version={self.api_version!r})"


def _int_env(name: str, default: int) -> int:
    raw = os.getenv(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ValueError(f"{name} must be an integer, got {raw!r}") from exc
    if value <= 0:
        raise ValueError(f"{name} must be positive, got {value}")
    return value


def get_gemini_settings() -> GeminiSettings:
    """Read Gemini settings from the environment (call-time, so tests can patch env)."""
    return GeminiSettings(
        api_key=os.getenv("GEMINI_API_KEY", "").strip() or None,
        model=os.getenv("GEMINI_MODEL", "").strip() or "gemini-2.5-flash",
        rpm=_int_env("GEMINI_RPM", 10),
        api_version=os.getenv("GEMINI_API_VERSION", "").strip() or "v1beta",
        timeout_s=float(os.getenv("GEMINI_TIMEOUT_S", "").strip() or 240),
    )


def get_socrata_app_token() -> str | None:
    return os.getenv("SOCRATA_APP_TOKEN", "").strip() or None
