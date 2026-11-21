"""Common detector interface for Project B.

Every detector (rule, statistical, LLM) returns a Detection for one batch:
  rows   : boolean Series aligned with batch.index (True = this row has the problem)
  batch  : True if the batch as a whole is flagged (schema-level problems)
  alerts : human-readable messages - used to judge how clearly each alert explains itself
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from project_b.reference import COLUMNS

EXPECTED_DTYPES = {"unique_key": "int64", "latitude": "float64", "longitude": "float64"}  # others: object (string)


@dataclass
class Detection:
    rows: pd.Series
    batch: bool = False
    alerts: list[str] = field(default_factory=list)
    meta: dict[str, Any] = field(default_factory=dict)

    @classmethod
    def empty(cls, batch_df: pd.DataFrame) -> "Detection":
        return cls(pd.Series(False, index=batch_df.index))

    def add_rows(self, mask: pd.Series, message: str, max_examples: int = 3) -> None:
        mask = mask.reindex(self.rows.index, fill_value=False).fillna(False).astype(bool)
        if mask.any():
            self.rows = self.rows | mask
            ids = list(mask[mask].index[:max_examples])
            self.alerts.append(f"{message} [{int(mask.sum())} rows, e.g. index {ids}]")


def col(batch: pd.DataFrame, name: str) -> pd.Series:
    """Column if present, else an all-null Series (a missing column is a schema alert, not a crash)."""
    return batch[name] if name in batch.columns else pd.Series([None] * len(batch), index=batch.index, dtype=object)


def has_columns(batch: pd.DataFrame, *names: str) -> bool:
    return all(n in batch.columns for n in names)


__all__ = ["Detection", "EXPECTED_DTYPES", "COLUMNS", "col", "has_columns"]
