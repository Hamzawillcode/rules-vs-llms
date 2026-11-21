"""Accuracy and detection metrics used across both projects."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Sequence


def rupee_exact_accuracy(predicted: Sequence[int | float | None], expected: Sequence[int | float]) -> float:
    """Fraction of cases where the predicted tax equals expected exactly, after
    rounding to whole rupees. A missing/None prediction counts as wrong."""
    if len(predicted) != len(expected):
        raise ValueError("predicted and expected must be the same length")
    if not expected:
        return 0.0
    hits = sum(1 for p, e in zip(predicted, expected) if p is not None and round(p) == round(e))
    return hits / len(expected)


@dataclass
class DetectionCounts:
    tp: int = 0
    fp: int = 0
    fn: int = 0
    tn: int = 0

    @property
    def detection_rate(self) -> float:
        """Recall: share of injected problems that were flagged."""
        denom = self.tp + self.fn
        return self.tp / denom if denom else 0.0

    @property
    def false_alarm_rate(self) -> float:
        """Share of clean items that were (wrongly) flagged."""
        denom = self.fp + self.tn
        return self.fp / denom if denom else 0.0

    @property
    def precision(self) -> float:
        denom = self.tp + self.fp
        return self.tp / denom if denom else 0.0


def confusion(flagged: Iterable[bool], is_bad: Iterable[bool]) -> DetectionCounts:
    """Build TP/FP/FN/TN from parallel boolean sequences."""
    c = DetectionCounts()
    for f, b in zip(flagged, is_bad, strict=True):
        if f and b:
            c.tp += 1
        elif f and not b:
            c.fp += 1
        elif not f and b:
            c.fn += 1
        else:
            c.tn += 1
    return c
