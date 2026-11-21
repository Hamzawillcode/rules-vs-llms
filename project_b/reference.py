"""Shared reference knowledge for Project B: data loading, NYC geography, regex patterns.

These are DECLARATIVE facts (used by the rule detectors and the profiler), kept in one place
so a reviewer can audit them.
"""
from __future__ import annotations

import re

import pandas as pd

from shared.config import NYC311_PARQUET

COLUMNS = ["unique_key", "created_date", "closed_date", "agency", "complaint_type", "descriptor",
           "incident_zip", "borough", "latitude", "longitude", "status", "resolution_description"]
BOROUGHS = ["MANHATTAN", "BRONX", "BROOKLYN", "QUEENS", "STATEN ISLAND"]
NYC_BBOX = {"lat": (40.47, 40.93), "lon": (-74.27, -73.68)}

# USPS ZIP prefixes by borough (3-digit). Queens spans several prefixes; a handful of ZIPs
# straddle borough lines, which is why the rule can only be approximate.
ZIP_PREFIX_BOROUGH = {
    "100": "MANHATTAN", "101": "MANHATTAN", "102": "MANHATTAN",
    "103": "STATEN ISLAND", "104": "BRONX", "112": "BROOKLYN",
    "110": "QUEENS", "111": "QUEENS", "113": "QUEENS", "114": "QUEENS", "116": "QUEENS",
}

PHONE_RE = r"(?:\(\d{3}\)\s*|\b\d{3}[-.\s])\d{3}[-.\s]\d{4}\b"
EMAIL_RE = r"\b[\w.+-]+@[\w-]+\.[\w.-]+\b"
# Title + capitalised surname, or "my name is X Y" — the cheap rule for names (deliberately narrow)
NAME_RE = r"\b(?:Mr|Mrs|Ms|Dr)\.?\s+[A-Z][a-z]+|\b(?:[Mm]y name is|[Cc]aller|[Cc]ontact)\s+[A-Z][a-z]+\s+[A-Z][a-z]+"
PII_RES = {"phone": re.compile(PHONE_RE), "email": re.compile(EMAIL_RE), "name": re.compile(NAME_RE)}

DATE_FMT = "%Y-%m-%dT%H:%M:%S.%f"


def borough_from_zip(z) -> str | None:
    if not isinstance(z, str) or len(z) < 3:
        return None
    return ZIP_PREFIX_BOROUGH.get(z[:3])


def load_raw(columns: list[str] | None = None) -> pd.DataFrame:
    """The verified snapshot from scripts/download_nyc311.py, all columns as strings."""
    if not NYC311_PARQUET.exists():
        raise FileNotFoundError(f"{NYC311_PARQUET} missing - run: python -m scripts.download_nyc311")
    return pd.read_parquet(NYC311_PARQUET, columns=columns)
