"""Timing, determinism and cost helpers shared by Project A and Project B.

All numbers produced here are MEASURED. Anything extrapolated (e.g. cost at
50M rows/day) must be computed by the caller and labelled as an estimate.
"""
from __future__ import annotations

import json
import statistics
import time
from dataclasses import asdict, dataclass
from typing import Any, Callable, Iterable


@dataclass
class LatencyStats:
    n: int
    mean_ms: float
    p50_ms: float
    p95_ms: float
    max_ms: float

    @classmethod
    def from_seconds(cls, samples: Iterable[float]) -> "LatencyStats":
        ms = sorted(s * 1000 for s in samples)
        if not ms:
            return cls(0, 0.0, 0.0, 0.0, 0.0)
        p95_idx = min(len(ms) - 1, max(0, int(round(0.95 * len(ms))) - 1))
        return cls(len(ms), statistics.fmean(ms), statistics.median(ms), ms[p95_idx], ms[-1])

    def as_dict(self) -> dict[str, float]:
        return asdict(self)


def timed(fn: Callable[..., Any], *args, **kwargs) -> tuple[Any, float]:
    """Run fn and return (result, seconds). Uses a monotonic high-resolution clock."""
    t0 = time.perf_counter()
    result = fn(*args, **kwargs)
    return result, time.perf_counter() - t0


def _canonical(value: Any) -> str:
    """Stable string form so dicts with the same content compare equal."""
    try:
        return json.dumps(value, sort_keys=True, default=str)
    except TypeError:
        return repr(value)


@dataclass
class DeterminismResult:
    runs: int
    distinct_outputs: int
    errors: int
    outputs: list[str]

    @property
    def deterministic(self) -> bool:
        return self.errors == 0 and self.distinct_outputs == 1


def repeat_for_determinism(fn: Callable[[], Any], runs: int = 10) -> DeterminismResult:
    """Call fn `runs` times on the same input; count distinct outputs (Task A4: 'repeated 10 times')."""
    outputs: list[str] = []
    errors = 0
    for _ in range(runs):
        try:
            outputs.append(_canonical(fn()))
        except Exception as exc:  # noqa: BLE001 — an error is a distinct, non-deterministic outcome
            errors += 1
            outputs.append(f"<error {type(exc).__name__}>")
    return DeterminismResult(runs, len(set(outputs)), errors, outputs)


def cost_per_n(total_cost_usd: float, n_requests: int, per: int = 1000) -> float:
    """Scale a measured total to cost per `per` requests (or rows)."""
    if n_requests <= 0:
        return 0.0
    return total_cost_usd / n_requests * per


def throughput(n_items: int, seconds: float) -> float:
    """Items per second; 0 if nothing was timed."""
    return n_items / seconds if seconds > 0 else 0.0
