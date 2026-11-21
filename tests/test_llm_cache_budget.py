"""Response cache (replay without quota) and the per-purpose daily budget."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from shared.config import GeminiSettings
from shared.gemini_client import GeminiBudgetExceeded, GeminiCacheMiss, GeminiClient
from shared.llm_cache import CallBudget, ResponseCache

S = GeminiSettings(api_key="k", model="m-default", rpm=60000)


class Models:
    def __init__(self):
        self.calls = 0

    def generate_content(self, model, contents, config):
        self.calls += 1
        return SimpleNamespace(text='{"v": %d}' % self.calls, candidates=[],
                               usage_metadata=SimpleNamespace(prompt_token_count=5, candidates_token_count=2,
                                                              thoughts_token_count=0))


def client(tmp_path, caps, model="m1"):
    models = Models()
    c = GeminiClient(S, sdk_client=SimpleNamespace(models=models), model=model, purpose="project_a",
                     cache=ResponseCache(tmp_path / "cache"), budget=CallBudget(tmp_path / "ledger.json", caps))
    return c, models


def test_cached_mode_replays_without_calling(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_MODE", "cached")
    c, models = client(tmp_path, {"project_a": {"m1": 5}})
    first = c.generate_json("q", {"type": "object"})
    second = c.generate_json("q", {"type": "object"})
    assert models.calls == 1 and second.replayed and second.parsed == first.parsed
    assert c.generate_json("q", {"type": "object"}, cache_tag="repeat2").parsed == {"v": 2}  # tag = new call


def test_replay_mode_never_calls(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_MODE", "replay")
    c, models = client(tmp_path, {"project_a": {"m1": 5}})
    with pytest.raises(GeminiCacheMiss):
        c.generate_text("unseen")
    assert models.calls == 0


def test_budget_caps_live_calls_and_protects_unlisted_models(tmp_path, monkeypatch):
    monkeypatch.setenv("LLM_MODE", "live")
    c, models = client(tmp_path, {"project_a": {"m1": 2}})
    c.generate_text("a"); c.generate_text("b")
    with pytest.raises(GeminiBudgetExceeded):
        c.generate_text("c")
    assert models.calls == 2
    other, m2 = client(tmp_path, {"project_a": {"m1": 2}, "project_b": {"reserved": 18}}, model="reserved")
    with pytest.raises(GeminiBudgetExceeded):  # project_a may not touch project_b's model
        other.generate_text("x")
    assert m2.calls == 0
