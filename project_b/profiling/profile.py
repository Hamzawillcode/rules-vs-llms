"""Task B1 — profile the raw 2023 NYC 311 data for quality problems that ALREADY exist.

    python -m project_b.profiling.profile

Reads the verified snapshot (all columns as raw strings), runs vectorised checks over all
3.2M rows, and writes results/project_b_profile.json (counts + examples per issue).
"""
from __future__ import annotations

import json
import logging
import re
import sys
import time
from typing import Any

import numpy as np
import pandas as pd

from project_b.reference import (
    NYC_BBOX, PHONE_RE, EMAIL_RE, borough_from_zip, load_raw,
)
from shared.config import RESULTS_DIR

log = logging.getLogger(__name__)
OUT = RESULTS_DIR / "project_b_profile.json"


def _examples(df: pd.DataFrame, mask: pd.Series, cols: list[str], n: int = 3) -> list[dict[str, Any]]:
    return df.loc[mask, ["unique_key", *cols]].head(n).astype(str).to_dict("records")


def profile(df: pd.DataFrame) -> dict[str, Any]:
    n = len(df)
    issues: dict[str, Any] = {}

    def add(name: str, mask: pd.Series, cols: list[str], note: str) -> None:
        cnt = int(mask.sum())
        issues[name] = {"count": cnt, "pct": round(100 * cnt / n, 3), "note": note, "examples": _examples(df, mask, cols)}

    nulls = {c: int(df[c].isna().sum()) for c in df.columns}
    created = pd.to_datetime(df["created_date"], format="%Y-%m-%dT%H:%M:%S.%f", errors="coerce")
    closed = pd.to_datetime(df["closed_date"], format="%Y-%m-%dT%H:%M:%S.%f", errors="coerce")

    add("closed_before_created", closed < created, ["created_date", "closed_date", "agency", "status"],
        "closed_date earlier than created_date (negative resolution time)")
    add("closed_equals_created", closed == created, ["created_date", "closed_date", "agency"],
        "closed at the exact same second as created (often auto-closed / placeholder)")
    add("closed_far_future", closed > pd.Timestamp("2026-01-01"), ["created_date", "closed_date", "agency"],
        "closed_date years in the future")
    midnight = created.dt.strftime("%H:%M:%S") == "00:00:00"
    add("created_exactly_midnight", midnight, ["created_date", "agency", "complaint_type"],
        "created at exactly 00:00:00 - likely date-only timestamps (time unknown)")
    add("status_closed_no_closed_date", (df["status"] == "Closed") & closed.isna(), ["status", "closed_date", "agency"],
        "status Closed but no closed_date")
    add("status_open_with_closed_date", df["status"].isin(["Open", "In Progress", "Assigned", "Pending"]) & closed.notna(),
        ["status", "closed_date", "agency"], "open-type status but a closed_date is set")

    lat = pd.to_numeric(df["latitude"], errors="coerce")
    lon = pd.to_numeric(df["longitude"], errors="coerce")
    add("missing_coordinates", lat.isna() | lon.isna(), ["incident_zip", "borough", "agency"], "latitude/longitude missing")
    out_box = lat.notna() & ~(lat.between(*NYC_BBOX["lat"]) & lon.between(*NYC_BBOX["lon"]))
    add("coordinates_outside_nyc", out_box, ["latitude", "longitude", "borough"], "coordinates outside the NYC bounding box")

    z = df["incident_zip"].str.strip()
    bad_fmt = z.notna() & ~z.str.fullmatch(r"\d{5}", na=False)
    add("zip_bad_format", bad_fmt, ["incident_zip", "borough"], "incident_zip not a 5-digit code")
    zb = z.map(borough_from_zip)
    non_nyc = z.notna() & ~bad_fmt & zb.isna()
    add("zip_outside_nyc", non_nyc, ["incident_zip", "borough"], "valid 5-digit ZIP but not an NYC ZIP range")
    known = df["borough"].isin(["MANHATTAN", "BRONX", "BROOKLYN", "QUEENS", "STATEN ISLAND"])
    mism = zb.notna() & known & (zb != df["borough"])
    add("zip_borough_mismatch", mism, ["incident_zip", "borough"],
        "ZIP prefix belongs to a different borough (prefix rule; some ZIPs legitimately straddle boroughs)")
    add("borough_unspecified", df["borough"].eq("Unspecified") | df["borough"].isna(), ["borough", "incident_zip", "agency"],
        "borough Unspecified or missing")

    dup_cols = [c for c in df.columns if c != "unique_key"]
    dup = df.duplicated(subset=dup_cols, keep="first")
    add("exact_duplicates_except_key", dup, ["created_date", "complaint_type", "incident_zip"],
        "rows identical in every column except unique_key")

    res = df["resolution_description"].fillna("")
    add("mojibake_text", res.str.contains("â\u0080", regex=False), ["resolution_description"],
        "double-encoded UTF-8 (e.g. a right quote stored as a-circumflex + control chars)")
    add("pii_phone_in_text", res.str.contains(PHONE_RE, regex=True), ["resolution_description"],
        "phone-number-like pattern inside resolution_description")
    add("pii_email_in_text", res.str.contains(EMAIL_RE, regex=True), ["resolution_description"],
        "email address inside resolution_description")
    phones = res.str.extract("(" + PHONE_RE + ")")[0].dropna()
    freq = phones.value_counts()
    issues["pii_phone_frequency_analysis"] = {
        "count": int(freq[freq < 5].sum()), "distinct_numbers": int(freq.size),
        "matches_total": int(freq.sum()), "top_numbers": {k: int(v) for k, v in freq.head(5).items()},
        "note": "phone-like matches are overwhelmingly a few institutional hotlines repeated thousands of times; "
                "'count' = matches of numbers seen <5 times (the only candidates for personal data). "
                "A regex-only PII rule would raise every match as a false alarm."}
    desc = df["descriptor"].fillna("")
    add("pii_phone_in_descriptor", desc.str.contains(PHONE_RE, regex=True), ["descriptor"], "phone-like pattern in descriptor")

    ct = df["complaint_type"].dropna()
    case_groups = ct.drop_duplicates().groupby(ct.drop_duplicates().str.lower()).size()
    variants = case_groups[case_groups > 1]
    issues["complaint_type_case_variants"] = {
        "count": int(len(variants)), "note": "complaint_type values differing only by letter case",
        "examples": [list(ct[ct.str.lower() == v].unique()[:3]) for v in variants.index[:5]]}

    closed_words = res.str.contains(r"\b(?:closed|resolved|completed|no further action)\b", case=False, regex=True)
    add("open_status_but_resolution_says_closed",
        df["status"].isin(["Open", "In Progress", "Assigned"]) & closed_words, ["status", "resolution_description"],
        "status is open-type but resolution text says the request was closed/resolved")

    return {"rows": n, "columns": list(df.columns), "null_counts": nulls,
            "status_values": df["status"].value_counts(dropna=False).head(10).to_dict(),
            "n_agencies": int(df["agency"].nunique()), "n_complaint_types": int(df["complaint_type"].nunique()),
            "issues": issues}


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    t0 = time.perf_counter()
    df = load_raw()
    rep = profile(df)
    rep["profile_seconds"] = round(time.perf_counter() - t0, 1)
    OUT.write_text(json.dumps(rep, indent=1, default=str))
    for k, v in rep["issues"].items():
        print(f"{k:<40} {v['count']:>10,}  {v.get('pct', '')}")
    print(f"profiled {rep['rows']:,} rows in {rep['profile_seconds']} s -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
