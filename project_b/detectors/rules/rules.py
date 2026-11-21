"""(a) Declarative rule / schema detectors — one per problem type.

Rules encode facts that are TRUE BY DEFINITION (a schema, a date format, the NYC bounding box,
ZIP-prefix geography, 'closed cannot precede created', regex shapes). They need no training,
run in microseconds per row, and every alert states the exact violated condition.
The `allow` lists (institutional phone numbers / emails, seen complaint-descriptor pairs) are
configuration produced by profiling, reviewed once, and stored as data.
"""
from __future__ import annotations

import re
from typing import Any, Callable

import numpy as np
import pandas as pd

from project_b.detectors.base import COLUMNS, EXPECTED_DTYPES, Detection, col, has_columns
from project_b.reference import DATE_FMT, NYC_BBOX, PII_RES, borough_from_zip

ISO_RE = r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}$"
OPEN_STATUSES = {"Open", "In Progress", "Assigned", "Pending", "Started"}
CLOSED_WORDS = re.compile(r"\b(?:closed|resolved|completed|no further action|has been fixed|was inspected)\b", re.I)
OPEN_WORDS = re.compile(r"\b(?:still open|pending|in progress|will visit|is scheduled|has been assigned|been received)\b", re.I)


def r_schema(batch: pd.DataFrame, cfg: dict[str, Any]) -> Detection:
    d = Detection.empty(batch)
    missing = [c for c in COLUMNS if c not in batch.columns]
    extra = [c for c in batch.columns if c not in COLUMNS]
    if missing or extra:
        d.batch = True
        d.alerts.append(f"schema: missing columns {missing}, unexpected columns {extra}")
    return d


def r_types(batch: pd.DataFrame, cfg: dict[str, Any]) -> Detection:
    d = Detection.empty(batch)
    for c, dtype in EXPECTED_DTYPES.items():
        if c in batch.columns and str(batch[c].dtype) != dtype:
            d.batch = True
            d.alerts.append(f"type: column '{c}' is {batch[c].dtype}, expected {dtype}")
    return d


def r_date_format(batch, cfg):
    d = Detection.empty(batch)
    s = col(batch, "created_date").astype(str)
    bad = ~s.str.match(ISO_RE)
    d.add_rows(bad, "created_date not in ISO format YYYY-MM-DDTHH:MM:SS.mmm")
    d.batch = bool(bad.any())
    return d


def r_lat_lon(batch, cfg):
    d = Detection.empty(batch)
    lat = pd.to_numeric(col(batch, "latitude"), errors="coerce")
    lon = pd.to_numeric(col(batch, "longitude"), errors="coerce")
    out = lat.notna() & ~(lat.between(*NYC_BBOX["lat"]) & lon.between(*NYC_BBOX["lon"]))
    swapped = out & lon.between(*NYC_BBOX["lat"]) & lat.between(*NYC_BBOX["lon"])
    d.add_rows(swapped, "latitude/longitude swapped (values fit the NYC box only when exchanged)")
    d.add_rows(out & ~swapped, "coordinates outside the NYC bounding box")
    return d


def r_exact_dup(batch, cfg):
    d = Detection.empty(batch)
    d.add_rows(batch.astype(str).duplicated(keep="first"), "exact duplicate of an earlier row (all columns equal)")
    return d


def _norm_text(s: pd.Series) -> pd.Series:
    return s.astype(str).str.lower().str.replace(r"[^a-z0-9]+", " ", regex=True).str.strip()


def r_near_dup(batch, cfg):
    """Same place + complaint + normalised descriptor, created within 10 minutes of an earlier row, different key."""
    d = Detection.empty(batch)
    if not has_columns(batch, "created_date", "complaint_type", "incident_zip", "descriptor"):
        return d
    t = pd.to_datetime(batch["created_date"], format=DATE_FMT, errors="coerce")
    key = (batch["complaint_type"].astype(str) + "|" + batch["incident_zip"].astype(str) + "|"
           + _norm_text(batch["descriptor"]) + "|" + col(batch, "latitude").astype(str))
    df = pd.DataFrame({"key": key, "t": t, "uk": col(batch, "unique_key").astype(str)}).sort_values(["key", "t"])
    same = df["key"].eq(df["key"].shift()) & (df["t"] - df["t"].shift()).dt.total_seconds().between(0, 600) & df["uk"].ne(df["uk"].shift())
    d.add_rows(same.reindex(batch.index, fill_value=False), "near-duplicate: same complaint, place and text within 10 minutes")
    return d


def r_null_spike(batch, cfg):
    """Any agency whose key fields are null in more than 50% of its rows (fixed threshold)."""
    d = Detection.empty(batch)
    if "agency" not in batch.columns:
        return d
    nullish = col(batch, "resolution_description").isna() | col(batch, "closed_date").isna()
    rate = nullish.groupby(batch["agency"]).mean()
    for agency in rate[(rate > 0.5) & (batch["agency"].value_counts().reindex(rate.index) >= 10)].index:
        d.batch = True
        d.add_rows((batch["agency"] == agency) & nullish, f"agency {agency}: {rate[agency]:.0%} of rows have null resolution/closed_date (>50% rule)")
    return d


def r_closed_before_created(batch, cfg):
    d = Detection.empty(batch)
    c = pd.to_datetime(col(batch, "created_date"), format=DATE_FMT, errors="coerce")
    z = pd.to_datetime(col(batch, "closed_date"), format=DATE_FMT, errors="coerce")
    d.add_rows(z < c, "closed_date earlier than created_date")
    return d


def r_zip_borough(batch, cfg):
    d = Detection.empty(batch)
    zb = col(batch, "incident_zip").map(borough_from_zip)
    d.add_rows(zb.notna() & col(batch, "borough").notna() & (zb != col(batch, "borough")),
               "ZIP prefix belongs to a different borough than the borough column")
    return d


def r_complaint_descriptor(batch, cfg):
    d = Detection.empty(batch)
    pairs = cfg["allowed_pairs"]
    p = col(batch, "complaint_type").astype(str) + "||" + col(batch, "descriptor").astype(str)
    d.add_rows(~p.isin(pairs), "complaint_type/descriptor pair not in the allowed-pairs list")
    return d


def r_resolution_status(batch, cfg):
    d = Detection.empty(batch)
    status = col(batch, "status").astype(str)
    text = col(batch, "resolution_description").fillna("").astype(str)
    d.add_rows(status.isin(OPEN_STATUSES) & text.str.contains(CLOSED_WORDS), "status is open but resolution text says closed/resolved")
    d.add_rows(status.eq("Closed") & text.str.contains(OPEN_WORDS), "status is Closed but resolution text says still open/pending")
    return d


def r_pii(batch, cfg):
    d = Detection.empty(batch)
    text = col(batch, "resolution_description").fillna("").astype(str)
    allow = cfg["pii_allowlist"]
    for kind, rx in PII_RES.items():
        found = text.map(lambda t, rx=rx: [m for m in rx.findall(t) if m not in allow])
        d.add_rows(found.map(bool), f"possible personal data ({kind}) in resolution_description")
    return d


RULES: dict[str, Callable[[pd.DataFrame, dict], Detection]] = {
    "renamed_or_dropped_column": r_schema, "type_change": r_types, "date_format_switch": r_date_format,
    "lat_lon_swap": r_lat_lon, "exact_duplicates": r_exact_dup, "near_duplicates": r_near_dup,
    "null_spike_agency": r_null_spike, "closed_before_created": r_closed_before_created,
    "zip_borough_mismatch": r_zip_borough, "complaint_descriptor_mismatch": r_complaint_descriptor,
    "resolution_status_contradiction": r_resolution_status, "pii_in_text": r_pii,
}
