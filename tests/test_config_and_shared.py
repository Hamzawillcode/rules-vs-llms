"""Configuration, environment hygiene and shared metric helpers."""
from __future__ import annotations

import pytest

from shared import config
from shared.benchmarking import LatencyStats, cost_per_n, repeat_for_determinism
from shared.metrics import confusion, rupee_exact_accuracy


def test_paths_point_inside_repo():
    for p in (config.RESULTS_DIR, config.PROJECT_A_DATA, config.PROJECT_B_DATA, config.NYC311_PARQUET):
        assert config.REPO_ROOT in p.parents


def test_env_defaults(monkeypatch):
    monkeypatch.delenv("GEMINI_MODEL", raising=False)
    monkeypatch.delenv("GEMINI_RPM", raising=False)
    s = config.get_gemini_settings()
    assert s.model == "gemini-2.5-flash" and s.rpm == 10


def test_env_overrides_and_validation(monkeypatch):
    monkeypatch.setenv("GEMINI_MODEL", "gemini-2.5-flash-lite")
    monkeypatch.setenv("GEMINI_RPM", "5")
    s = config.get_gemini_settings()
    assert (s.model, s.rpm) == ("gemini-2.5-flash-lite", 5)
    monkeypatch.setenv("GEMINI_RPM", "fast")
    with pytest.raises(ValueError):
        config.get_gemini_settings()


def test_env_file_is_gitignored_and_example_has_no_secret():
    gitignore = (config.REPO_ROOT / ".gitignore").read_text().splitlines()
    assert ".env" in gitignore
    example = (config.REPO_ROOT / ".env.example").read_text()
    assert "GEMINI_API_KEY=\n" in example  # empty value
    assert "GEMINI_MODEL=gemini-2.5-flash" in example


def test_configured_default_model_has_a_price():
    assert "gemini-2.5-flash" in config.GEMINI_PRICES_USD_PER_1M_TOKENS


def test_rupee_exact_accuracy():
    assert rupee_exact_accuracy([100, 200.4, None], [100, 200, 300]) == pytest.approx(2 / 3)
    with pytest.raises(ValueError):
        rupee_exact_accuracy([1], [1, 2])


def test_confusion_rates():
    c = confusion([True, True, False, False], [True, False, True, False])
    assert (c.tp, c.fp, c.fn, c.tn) == (1, 1, 1, 1)
    assert c.detection_rate == 0.5 and c.false_alarm_rate == 0.5


def test_determinism_helper():
    assert repeat_for_determinism(lambda: {"tax": 1}, runs=10).deterministic
    counter = iter(range(10))
    r = repeat_for_determinism(lambda: next(counter), runs=10)
    assert not r.deterministic and r.distinct_outputs == 10


def test_latency_and_cost_helpers():
    s = LatencyStats.from_seconds([0.1] * 19 + [1.0])
    assert s.p50_ms == pytest.approx(100) and s.max_ms == pytest.approx(1000)
    assert cost_per_n(0.5, 50, per=1000) == pytest.approx(10.0)
