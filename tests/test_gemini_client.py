"""Offline tests for the Gemini wrapper using a fake SDK client and the SDK's real error classes."""
from __future__ import annotations

import time
from types import SimpleNamespace

import pytest
from google.genai import errors

from shared.config import GeminiSettings
from shared.gemini_client import (
    GeminiCallFailed,
    GeminiClient,
    GeminiConfigError,
    GeminiQuotaExhausted,
    LLMOutputError,
    RateLimiter,
)

FAST = GeminiSettings(api_key="test-key", model="gemini-2.5-flash", rpm=60_000)


def _resp(text, prompt_tokens=10, out_tokens=5, thoughts=0):
    return SimpleNamespace(
        text=text,
        usage_metadata=SimpleNamespace(prompt_token_count=prompt_tokens, candidates_token_count=out_tokens,
                                       thoughts_token_count=thoughts),
        candidates=[SimpleNamespace(finish_reason=SimpleNamespace(name="STOP"))],
    )


def _rate_limit_error(per_day=False):
    quota = "GenerateRequestsPerDayPerProjectPerModel-FreeTier" if per_day else "GenerateRequestsPerMinute"
    return errors.ClientError(429, {"error": {"code": 429, "message": f"quota exceeded {quota}",
                                              "status": "RESOURCE_EXHAUSTED",
                                              "details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo",
                                                           "retryDelay": "0.01s"}]}})


class FakeModels:
    def __init__(self, outcomes):
        self.outcomes = list(outcomes)  # each: response object or exception
        self.calls = 0

    def generate_content(self, model, contents, config):
        self.calls += 1
        out = self.outcomes.pop(0)
        if isinstance(out, Exception):
            raise out
        return out

    def get(self, model):
        if model == "missing-model":
            raise errors.ClientError(404, {"error": {"code": 404, "message": "not found", "status": "NOT_FOUND"}})
        return SimpleNamespace(display_name="Gemini 2.5 Flash", supported_actions=["generateContent"])


def make(outcomes, **kw):
    fake = SimpleNamespace(models=FakeModels(outcomes))
    return GeminiClient(FAST, sdk_client=fake, base_backoff_s=0.01, **kw), fake.models


def test_missing_key_raises_config_error():
    with pytest.raises(GeminiConfigError):
        GeminiClient(GeminiSettings(api_key=None, model="gemini-2.5-flash", rpm=10))


def test_settings_repr_never_leaks_key():
    s = GeminiSettings(api_key="AIza-SECRET-123", model="m", rpm=10)
    assert "SECRET" not in repr(s) and "<set>" in repr(s)


def test_generate_text_records_tokens_latency_and_cost():
    client, _ = make([_resp("hello", 1000, 200, thoughts=300)])
    r = client.generate_text("hi")
    assert r.text == "hello" and r.attempts == 1
    assert (r.input_tokens, r.output_tokens, r.thinking_tokens) == (1000, 200, 300)
    # 1000*0.30/1e6 + (200+300)*2.50/1e6
    assert r.cost_usd() == pytest.approx(0.0003 + 0.00125)
    assert client.usage_summary()["calls"] == 1


def test_generate_json_parses_dict_schema():
    client, _ = make([_resp('{"sum": 5000, "explanation": "x"}')])
    r = client.generate_json("q", {"type": "object"})
    assert r.parsed == {"sum": 5000, "explanation": "x"}


def test_invalid_json_is_reported_not_retried():
    client, models = make([_resp("not json at all")])
    with pytest.raises(LLMOutputError) as ei:
        client.generate_json("q", {"type": "object"})
    assert ei.value.raw_text == "not json at all"
    assert models.calls == 1  # failure surfaced, not hidden by a silent retry


def test_empty_response_raises_output_error():
    client, _ = make([_resp(None)])
    with pytest.raises(LLMOutputError):
        client.generate_text("q")


def test_retries_per_minute_rate_limit_then_succeeds():
    client, models = make([_rate_limit_error(), errors.ServerError(503, {"error": {"message": "overloaded"}}), _resp("ok")])
    r = client.generate_text("q")
    assert r.text == "ok" and r.attempts == 3 and models.calls == 3


def test_daily_quota_fails_fast_without_retry():
    client, models = make([_rate_limit_error(per_day=True), _resp("never reached")])
    with pytest.raises(GeminiQuotaExhausted):
        client.generate_text("q")
    assert models.calls == 1


def test_auth_error_is_not_retried():
    client, models = make([errors.ClientError(403, {"error": {"message": "API key invalid"}}), _resp("x")])
    with pytest.raises(GeminiCallFailed):
        client.generate_text("q")
    assert models.calls == 1


def test_gives_up_after_max_retries():
    client, models = make([errors.ServerError(500, {"error": {"message": "boom"}})] * 4, max_retries=2)
    with pytest.raises(GeminiCallFailed, match="gave up"):
        client.generate_text("q")
    assert models.calls == 3


def test_model_availability_check():
    client, _ = make([])
    assert client.check_model_available()[0] is True
    client.model = "missing-model"
    ok, msg = client.check_model_available()
    assert ok is False and "missing-model" in msg


def test_rate_limiter_spaces_calls():
    rl = RateLimiter(rpm=600)  # 0.1 s apart
    t0 = time.monotonic()
    for _ in range(3):
        rl.wait()
    assert time.monotonic() - t0 >= 0.19
