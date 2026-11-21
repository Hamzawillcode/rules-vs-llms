"""Response cache + daily call budget for the Gemini free tier.

Why: the free tier allows ~20 requests/day per model (measured: gemini-2.5-flash = 20).
  * ResponseCache  - every live response is saved (results/llm_cache/). `run_all` replays
                     them, so every reported number is reproducible without spending quota.
  * CallBudget     - hard per-(purpose, model) daily caps. Project B's models are reserved
                     for Project B: any purpose/model pair not in the table gets 0 calls.

Modes (env LLM_MODE):
  replay  - cache only; a miss raises GeminiCacheMiss (no network, no quota). Default in run_all.
  cached  - use the cache when present, otherwise call live and save.   (default)
  live    - always call live and overwrite the cache entry.
"""
from __future__ import annotations

import hashlib
import json
import os
import threading
from datetime import datetime
from pathlib import Path
from typing import Any
from zoneinfo import ZoneInfo

from shared.config import LLM_DAILY_BUDGET, RESULTS_DIR

CACHE_DIR = RESULTS_DIR / "llm_cache"
LEDGER = RESULTS_DIR / "llm_usage_ledger.json"
QUOTA_TZ = ZoneInfo("America/Los_Angeles")  # Gemini daily quotas reset at midnight Pacific


def llm_mode() -> str:
    mode = os.getenv("LLM_MODE", "cached").strip().lower()
    if mode not in {"replay", "cached", "live"}:
        raise ValueError(f"LLM_MODE must be replay|cached|live, got {mode!r}")
    return mode


def cache_key(model: str, contents: Any, config: dict[str, Any], tag: str = "") -> str:
    blob = json.dumps({"model": model, "contents": contents, "config": config, "tag": tag},
                      sort_keys=True, default=str)
    return hashlib.sha256(blob.encode()).hexdigest()


class ResponseCache:
    def __init__(self, directory: Path = CACHE_DIR):
        self.dir = directory

    def get(self, key: str) -> dict[str, Any] | None:
        p = self.dir / f"{key}.json"
        return json.loads(p.read_text()) if p.exists() else None

    def put(self, key: str, record: dict[str, Any]) -> None:
        self.dir.mkdir(parents=True, exist_ok=True)
        (self.dir / f"{key}.json").write_text(json.dumps(record, indent=1, default=str))


class CallBudget:
    """Counts live calls per Pacific day per (purpose, model) and refuses beyond the cap."""

    _lock = threading.Lock()

    def __init__(self, ledger: Path = LEDGER, caps: dict[str, dict[str, int]] | None = None):
        self.ledger = ledger
        self.caps = caps if caps is not None else LLM_DAILY_BUDGET

    @staticmethod
    def today() -> str:
        return datetime.now(QUOTA_TZ).date().isoformat()

    def _load(self) -> dict[str, Any]:
        return json.loads(self.ledger.read_text()) if self.ledger.exists() else {}

    def used(self, purpose: str, model: str) -> int:
        return self._load().get(self.today(), {}).get(f"{purpose}|{model}", 0)

    def cap(self, purpose: str, model: str) -> int:
        return self.caps.get(purpose, {}).get(model, 0)

    def remaining(self, purpose: str, model: str) -> int:
        return self.cap(purpose, model) - self.used(purpose, model)

    def record(self, purpose: str, model: str) -> None:
        with self._lock:
            data = self._load()
            day = data.setdefault(self.today(), {})
            k = f"{purpose}|{model}"
            day[k] = day.get(k, 0) + 1
            self.ledger.parent.mkdir(parents=True, exist_ok=True)
            self.ledger.write_text(json.dumps(data, indent=2, sort_keys=True))
