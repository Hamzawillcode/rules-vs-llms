"""Thin, measured wrapper around the official Google Gen AI SDK (`google-genai`).

Why a wrapper instead of calling the SDK everywhere?
  * One place for retries, rate limiting and error classification.
  * Every call returns token counts + latency, which Tasks A4 / B4 need for
    cost-per-1k-requests and cost-per-million-rows.
  * Tests can inject a fake SDK client, so the suite runs offline.

Retry policy (deliberately conservative):
  * RETRY   : 429 rate limit (per-minute), 5xx server errors, network errors.
  * NO RETRY: 400/401/403/404 (our bug or bad key — retrying cannot help),
              daily quota exhausted (retrying just burns time),
              malformed JSON output (counted as an LLM failure, not hidden).
"""
from __future__ import annotations

import json
import logging
import random
import re
import threading
import time
from dataclasses import dataclass, field
from typing import Any

from shared.config import (GEMINI_PRICES_USD_PER_1M_TOKENS, REFERENCE_PRICE_MODEL, GeminiSettings,
                           get_gemini_settings)
from shared.llm_cache import CallBudget, ResponseCache, cache_key, llm_mode

log = logging.getLogger(__name__)

RETRYABLE_STATUS = {429, 500, 502, 503, 504}


# ------------------------------------------------------------------ errors
class GeminiError(RuntimeError):
    """Base class for all errors raised by this wrapper."""


class GeminiConfigError(GeminiError):
    """Missing API key, unknown model, or SDK not installed."""


class GeminiQuotaExhausted(GeminiError):
    """Daily free-tier quota used up — retrying today will not help."""


class GeminiCallFailed(GeminiError):
    """Non-retryable API error, or retries exhausted."""


class GeminiBudgetExceeded(GeminiError):
    """Our own daily cap for this (purpose, model) is used up — protects other projects' quota."""


class GeminiCacheMiss(GeminiError):
    """LLM_MODE=replay and no recorded response exists for this exact request."""


class LLMOutputError(GeminiError):
    """The model answered, but not with usable output (empty, blocked, bad JSON)."""

    def __init__(self, message: str, raw_text: str | None = None):
        super().__init__(message)
        self.raw_text = raw_text


# ------------------------------------------------------------------ result type
@dataclass
class LLMResponse:
    text: str
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    thinking_tokens: int = 0
    latency_s: float = 0.0  # wall time of the successful attempt
    total_latency_s: float = 0.0  # including retries and throttle waits
    attempts: int = 1
    parsed: Any = None  # filled by generate_json
    finish_reason: str | None = None
    replayed: bool = False  # True when served from the response cache (latency is the recorded one)

    @property
    def billable_output_tokens(self) -> int:
        # Gemini bills thinking tokens at the output rate.
        return self.output_tokens + self.thinking_tokens

    def cost_usd(self) -> float | None:
        """Paid-tier-equivalent cost of this call (an ESTIMATE; free tier is $0)."""
        price = GEMINI_PRICES_USD_PER_1M_TOKENS.get(self.model)
        if price is None:
            return None
        return (self.input_tokens * price["input"] + self.billable_output_tokens * price["output"]) / 1e6

    def reference_cost_usd(self) -> float:
        """Cost of these tokens at REFERENCE_PRICE_MODEL list prices (labelled estimate; used when
        the model itself has no published price in the table, e.g. 3.x previews)."""
        price = GEMINI_PRICES_USD_PER_1M_TOKENS[REFERENCE_PRICE_MODEL]
        return (self.input_tokens * price["input"] + self.billable_output_tokens * price["output"]) / 1e6


# ------------------------------------------------------------------ throttle
class RateLimiter:
    """Spaces call *starts* at least 60/rpm seconds apart. Thread-safe."""

    def __init__(self, rpm: int):
        self.min_interval = 60.0 / rpm
        self._lock = threading.Lock()
        self._next_allowed = 0.0

    def wait(self) -> float:
        with self._lock:
            now = time.monotonic()
            delay = max(0.0, self._next_allowed - now)
            self._next_allowed = max(now, self._next_allowed) + self.min_interval
        if delay:
            time.sleep(delay)
        return delay


# ------------------------------------------------------------------ helpers
def _status_code(exc: Exception) -> int | None:
    code = getattr(exc, "code", None)
    return code if isinstance(code, int) else None


def _is_daily_quota(exc: Exception) -> bool:
    text = str(exc) + json.dumps(getattr(exc, "details", None) or getattr(exc, "response_json", None) or {}, default=str)
    return "PerDay" in text or "per day" in text.lower()


def _server_retry_delay(exc: Exception) -> float | None:
    """Extract google.rpc.RetryInfo.retryDelay (e.g. '37s') from a 429 body."""
    body = getattr(exc, "details", None) or getattr(exc, "response_json", None)
    match = re.search(r'"retryDelay":\s*"(\d+(?:\.\d+)?)s"', json.dumps(body, default=str)) if body else None
    return float(match.group(1)) if match else None


def _is_network_error(exc: Exception) -> bool:
    try:
        import httpx

        if isinstance(exc, httpx.TransportError):
            return True
    except ImportError:  # pragma: no cover
        pass
    return isinstance(exc, (ConnectionError, TimeoutError))


# ------------------------------------------------------------------ client
class GeminiClient:
    def __init__(
        self,
        settings: GeminiSettings | None = None,
        sdk_client: Any = None,
        max_retries: int = 5,
        base_backoff_s: float = 2.0,
        max_backoff_s: float = 60.0,
        model: str | None = None,
        purpose: str | None = None,
        cache: ResponseCache | None = None,
        budget: CallBudget | None = None,
    ):
        """purpose ('project_a' / 'project_b') turns on the response cache and the daily budget."""
        self.settings = settings or get_gemini_settings()
        self.model = model or self.settings.model
        self.purpose = purpose
        self.cache = cache if cache is not None else (ResponseCache() if purpose else None)
        self.budget = budget if budget is not None else (CallBudget() if purpose else None)
        self.max_retries = max_retries
        self.base_backoff_s = base_backoff_s
        self.max_backoff_s = max_backoff_s
        self.rate_limiter = RateLimiter(self.settings.rpm)
        self.call_log: list[LLMResponse] = []  # every successful call, for benchmarking

        if sdk_client is not None:  # injected (tests)
            self._client = sdk_client
            return
        if not self.settings.has_key:
            raise GeminiConfigError("GEMINI_API_KEY is not set. Copy .env.example to .env and add your key.")
        try:
            from google import genai
            from google.genai import types
        except ImportError as exc:  # pragma: no cover
            raise GeminiConfigError("google-genai not installed: pip install -r requirements.txt") from exc
        # JSON mode (response_mime_type / schemas) is only enabled on v1beta; the SDK default
        # (v1) rejects it with 400 INVALID_ARGUMENT — found by scripts/check_gemini.py.
        # The SDK has no request timeout by default: one stalled request hung a run for 27 min.
        self._client = genai.Client(api_key=self.settings.api_key,
                                    http_options=types.HttpOptions(api_version=self.settings.api_version,
                                                                   timeout=int(self.settings.timeout_s * 1000)))

    # -------------------------------------------------------------- availability
    def check_model_available(self) -> tuple[bool, str]:
        """Ask the API whether the configured model exists for this key.

        Returns (ok, message). Never raises for an unavailable model — callers
        decide what to do — but does surface auth errors in the message.
        """
        try:
            info = self._client.models.get(model=self.model)
        except Exception as exc:  # noqa: BLE001 — we classify and report
            return False, f"model {self.model!r} not available: {type(exc).__name__}: {exc}"
        actions = getattr(info, "supported_actions", None) or []
        if actions and "generateContent" not in actions:
            return False, f"model {self.model!r} exists but does not support generateContent"
        return True, f"model {self.model!r} available ({getattr(info, 'display_name', '') or 'no display name'})"

    # -------------------------------------------------------------- core call
    def _build_config(self, system, temperature, max_output_tokens, thinking_budget, seed, json_schema):
        from google.genai import types

        kwargs: dict[str, Any] = {"temperature": temperature}
        if system:
            kwargs["system_instruction"] = system
        if max_output_tokens:
            kwargs["max_output_tokens"] = max_output_tokens
        if seed is not None:
            kwargs["seed"] = seed
        if thinking_budget is not None:
            kwargs["thinking_config"] = types.ThinkingConfig(thinking_budget=thinking_budget)
        if json_schema is not None:
            kwargs["response_mime_type"] = "application/json"
            if isinstance(json_schema, dict):
                kwargs["response_json_schema"] = json_schema
            else:  # pydantic model class
                kwargs["response_schema"] = json_schema
        return types.GenerateContentConfig(**kwargs)

    def _call_with_retry(self, contents: Any, config: Any) -> tuple[Any, float, float, int]:
        t_start = time.perf_counter()
        attempt = 0
        while True:
            attempt += 1
            self.rate_limiter.wait()
            t_attempt = time.perf_counter()
            try:
                resp = self._client.models.generate_content(model=self.model, contents=contents, config=config)
                now = time.perf_counter()
                return resp, now - t_attempt, now - t_start, attempt
            except Exception as exc:  # noqa: BLE001 — classified below
                code = _status_code(exc)
                if code == 429 and _is_daily_quota(exc):
                    body = json.dumps(getattr(exc, "details", None) or {}, default=str)
                    limit = re.search(r'"quotaValue":\s*"(\d+)"', body)
                    wait = _server_retry_delay(exc)
                    raise GeminiQuotaExhausted(
                        f"Gemini free-tier daily quota exhausted for {self.model}"
                        f" (limit {limit.group(1) if limit else '?'} requests/day"
                        f"{f'; resets in ~{wait / 3600:.1f} h' if wait else ''})") from exc
                retryable = (code in RETRYABLE_STATUS) or (code is None and _is_network_error(exc))
                if not retryable:
                    raise GeminiCallFailed(f"non-retryable Gemini error (status={code}): {exc}") from exc
                if attempt > self.max_retries:
                    raise GeminiCallFailed(f"gave up after {attempt} attempts (status={code}): {exc}") from exc
                delay = _server_retry_delay(exc) or min(self.max_backoff_s, self.base_backoff_s * 2 ** (attempt - 1))
                delay += random.uniform(0, 0.5)  # jitter avoids synchronised retries across threads
                log.warning("Gemini attempt %d failed (status=%s); retrying in %.1fs", attempt, code, delay)
                time.sleep(delay)

    def _to_response(self, resp: Any, latency: float, total: float, attempts: int) -> LLMResponse:
        usage = getattr(resp, "usage_metadata", None)
        finish = None
        candidates = getattr(resp, "candidates", None) or []
        if candidates:
            fr = getattr(candidates[0], "finish_reason", None)
            finish = getattr(fr, "name", None) or (str(fr) if fr is not None else None)
        text = getattr(resp, "text", None)
        out = LLMResponse(
            text=text or "",
            model=self.model,
            input_tokens=(getattr(usage, "prompt_token_count", None) or 0) if usage else 0,
            output_tokens=(getattr(usage, "candidates_token_count", None) or 0) if usage else 0,
            thinking_tokens=(getattr(usage, "thoughts_token_count", None) or 0) if usage else 0,
            latency_s=latency,
            total_latency_s=total,
            attempts=attempts,
            finish_reason=finish,
        )
        self.call_log.append(out)
        if not text:
            raise LLMOutputError(f"empty response from model (finish_reason={finish})", raw_text=None)
        return out

    # -------------------------------------------------------------- public API
    def generate_text(
        self,
        prompt: Any,
        *,
        system: str | None = None,
        temperature: float = 0.0,
        max_output_tokens: int | None = None,
        thinking_budget: int | None = None,
        seed: int | None = None,
        cache_tag: str = "",
    ) -> LLMResponse:
        key_cfg = {"system": system, "temperature": temperature, "max_output_tokens": max_output_tokens,
                   "thinking_budget": thinking_budget, "seed": seed, "schema": None}
        return self._generate(prompt, lambda: self._build_config(system, temperature, max_output_tokens,
                                                                  thinking_budget, seed, None), key_cfg, cache_tag)

    def _generate(self, prompt: Any, make_config, key_cfg: dict[str, Any], cache_tag: str) -> LLMResponse:
        """Cache lookup -> budget check -> live call -> record. See shared/llm_cache.py for modes."""
        key = None
        if self.cache is not None:
            mode = llm_mode()
            key = cache_key(self.model, prompt, key_cfg, cache_tag)
            hit = self.cache.get(key) if mode in ("replay", "cached") else None
            if hit is not None:
                out = LLMResponse(text=hit["text"], model=hit["model"], input_tokens=hit["input_tokens"],
                                  output_tokens=hit["output_tokens"], thinking_tokens=hit["thinking_tokens"],
                                  latency_s=hit["latency_s"], total_latency_s=hit["total_latency_s"],
                                  attempts=hit["attempts"], finish_reason=hit.get("finish_reason"), replayed=True)
                self.call_log.append(out)
                if not out.text:
                    raise LLMOutputError(f"empty response from model (finish_reason={out.finish_reason})")
                return out
            if mode == "replay":
                raise GeminiCacheMiss(f"no recorded response for this {self.model} request (LLM_MODE=replay)")
        if self.budget is not None and self.purpose:
            if self.budget.remaining(self.purpose, self.model) <= 0:
                raise GeminiBudgetExceeded(
                    f"daily budget for {self.purpose}/{self.model} used ({self.budget.used(self.purpose, self.model)}"
                    f"/{self.budget.cap(self.purpose, self.model)}); protected to keep quota for other work")
            self.budget.record(self.purpose, self.model)  # count attempts, successful or not
        raw, latency, total, attempts = self._call_with_retry(prompt, make_config())
        try:
            out = self._to_response(raw, latency, total, attempts)
        finally:
            if key is not None:
                usage = getattr(raw, "usage_metadata", None)
                self.cache.put(key, {
                    "model": self.model, "text": getattr(raw, "text", None) or "", "latency_s": latency,
                    "total_latency_s": total, "attempts": attempts,
                    "input_tokens": (getattr(usage, "prompt_token_count", None) or 0) if usage else 0,
                    "output_tokens": (getattr(usage, "candidates_token_count", None) or 0) if usage else 0,
                    "thinking_tokens": (getattr(usage, "thoughts_token_count", None) or 0) if usage else 0,
                    "purpose": self.purpose, "tag": cache_tag, "prompt_sha256": key})
        return out

    def generate_json(
        self,
        prompt: Any,
        schema: Any,
        *,
        system: str | None = None,
        temperature: float = 0.0,
        max_output_tokens: int | None = None,
        thinking_budget: int | None = None,
        seed: int | None = None,
        cache_tag: str = "",
    ) -> LLMResponse:
        """Structured output. `schema` is a JSON-schema dict or a pydantic model class.

        `.parsed` holds a dict (dict schema) or a model instance (pydantic schema).
        Raises LLMOutputError if the text is not valid JSON — callers count that
        as a failure rather than us quietly retrying it away.
        """
        key_cfg = {"system": system, "temperature": temperature, "max_output_tokens": max_output_tokens,
                   "thinking_budget": thinking_budget, "seed": seed,
                   "schema": schema if isinstance(schema, dict) else getattr(schema, "__name__", str(schema))}
        out = self._generate(prompt, lambda: self._build_config(system, temperature, max_output_tokens,
                                                                 thinking_budget, seed, schema), key_cfg, cache_tag)
        try:
            data = json.loads(out.text)
        except json.JSONDecodeError as exc:
            raise LLMOutputError(f"model returned invalid JSON: {exc}", raw_text=out.text) from exc
        if isinstance(schema, dict):
            out.parsed = data
        else:
            try:
                out.parsed = schema.model_validate(data)
            except Exception as exc:  # pydantic.ValidationError
                raise LLMOutputError(f"JSON did not match schema: {exc}", raw_text=out.text) from exc
        return out

    # -------------------------------------------------------------- stats
    def usage_summary(self) -> dict[str, float]:
        calls = self.call_log
        costs = [c.cost_usd() for c in calls]
        return {
            "calls": len(calls),
            "input_tokens": sum(c.input_tokens for c in calls),
            "output_tokens": sum(c.output_tokens for c in calls),
            "thinking_tokens": sum(c.thinking_tokens for c in calls),
            "est_cost_usd_paid_tier": sum(c for c in costs if c is not None),
        }
