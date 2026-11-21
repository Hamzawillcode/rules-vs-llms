"""Task B2 — inject the 12 problem types into clean batches at a controlled rate, with labels.

Batches arrive in the INGEST SCHEMA the dashboards expect (see `to_ingest_schema`):
unique_key int64, latitude/longitude float64, dates as ISO strings, the rest strings.

    batch, labels = inject(clean_batch, "lat_lon_swap", rate=0.05, seed=1)
    labels.rows   -> boolean Series aligned with batch.index (True = corrupted row)
    labels.batch  -> True if the batch as a whole is corrupted (schema-level problems)
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np
import pandas as pd

from project_b.reference import BOROUGHS, DATE_FMT, EMAIL_RE, NYC_BBOX, PHONE_RE, ZIP_PREFIX_BOROUGH, borough_from_zip

PROBLEMS = [
    "renamed_or_dropped_column", "type_change", "date_format_switch", "lat_lon_swap", "exact_duplicates",
    "near_duplicates", "null_spike_agency", "closed_before_created", "zip_borough_mismatch",
    "complaint_descriptor_mismatch", "resolution_status_contradiction", "pii_in_text",
]
BATCH_LEVEL = {"renamed_or_dropped_column", "type_change"}  # labelled per batch, not per row
LETTER = dict(zip(PROBLEMS, "abcdefghijkl"))


@dataclass
class Labels:
    problem: str
    rows: pd.Series
    batch: bool
    info: dict[str, Any] = field(default_factory=dict)


# ------------------------------------------------------------------ clean data
def clean_pool(raw: pd.DataFrame) -> pd.DataFrame:
    """Rows with none of the issues found in profiling, so injected problems are the only problems."""
    import re
    created = pd.to_datetime(raw["created_date"], format=DATE_FMT, errors="coerce")
    closed = pd.to_datetime(raw["closed_date"], format=DATE_FMT, errors="coerce")
    lat = pd.to_numeric(raw["latitude"], errors="coerce")
    lon = pd.to_numeric(raw["longitude"], errors="coerce")
    z = raw["incident_zip"].fillna("").astype(str)
    boro = raw["borough"].fillna("").astype(str)
    res = raw["resolution_description"].fillna("").astype(str)
    ok = (created.notna() & closed.notna() & (closed > created) & (closed < pd.Timestamp("2025-01-01"))
          & lat.between(*NYC_BBOX["lat"]) & lon.between(*NYC_BBOX["lon"])
          & z.str.fullmatch(r"\d{5}") & (z.map(borough_from_zip).fillna("") == boro)
          & raw["status"].fillna("").eq("Closed") & raw["descriptor"].notna() & (res.str.len() > 20)
          & ~res.str.contains("â\u0080", regex=False)
          & ~res.str.contains(PHONE_RE, regex=True) & ~res.str.contains(EMAIL_RE, regex=True))
    ok = ok.fillna(False).astype(bool)
    pool = raw[ok].drop_duplicates(subset=[c for c in raw.columns if c != "unique_key"])
    return pool.reset_index(drop=True)


def to_ingest_schema(df: pd.DataFrame) -> pd.DataFrame:
    out = df.copy()
    out["unique_key"] = out["unique_key"].astype("int64")
    out["latitude"] = out["latitude"].astype("float64")
    out["longitude"] = out["longitude"].astype("float64")
    for c in out.columns:
        if c not in ("unique_key", "latitude", "longitude"):
            out[c] = out[c].astype(object)
    return out.reset_index(drop=True)


def sample_batch(pool: pd.DataFrame, size: int, seed: int) -> pd.DataFrame:
    return to_ingest_schema(pool.sample(n=size, random_state=seed))


# ------------------------------------------------------------------ injectors
def _choice(rng: np.random.Generator, seq):
    """Pick one element as a plain Python object (numpy.str_ breaks pandas strftime)."""
    seq = list(seq)
    return seq[int(rng.integers(len(seq)))]


def _pick(n: int, rate: float, rng: np.random.Generator) -> np.ndarray:
    k = max(1, int(round(n * rate)))
    return rng.choice(n, size=k, replace=False)


def _renamed_or_dropped(b, rate, rng, ctx):
    col = _choice(rng, ["incident_zip", "complaint_type", "closed_date", "borough", "status"])
    if rng.random() < 0.5:
        new = {"incident_zip": "zip_code", "complaint_type": "ComplaintType", "closed_date": "closed_dt",
               "borough": "Borough Name", "status": "request_status"}[col]
        return b.rename(columns={col: new}), None, True, {"renamed": f"{col}->{new}"}
    return b.drop(columns=[col]), None, True, {"dropped": col}


def _type_change(b, rate, rng, ctx):
    b = b.copy()
    col = _choice(rng, ["latitude", "longitude", "unique_key"])
    b[col] = b[col].map(lambda v: f"{v}").astype(object)  # numbers arriving as strings
    return b, None, True, {"column": col}


def _date_format_switch(b, rate, rng, ctx):
    b = b.copy()
    start = int(len(b) * rng.uniform(0.3, 0.8))  # switch partway through the batch
    idx = b.index[start:]
    fmt = _choice(rng, ["%m/%d/%Y %I:%M:%S %p", "%d-%m-%Y %H:%M"])
    b.loc[idx, "created_date"] = pd.to_datetime(b.loc[idx, "created_date"], format=DATE_FMT).dt.strftime(fmt)
    rows = pd.Series(False, index=b.index)
    rows.loc[idx] = True
    return b, rows, True, {"switch_at_row": start, "format": fmt}


def _lat_lon_swap(b, rate, rng, ctx):
    b = b.copy()
    i = b.index[_pick(len(b), rate, rng)]
    b.loc[i, ["latitude", "longitude"]] = b.loc[i, ["longitude", "latitude"]].to_numpy()
    return b, b.index.isin(i), False, {}


def _exact_duplicates(b, rate, rng, ctx):
    dup = b.iloc[_pick(len(b), rate, rng)]
    out = pd.concat([b, dup], ignore_index=True)
    rows = pd.Series([False] * len(b) + [True] * len(dup))
    return out, rows, False, {}


def _alter_text(t: str, rng) -> str:
    choice = rng.integers(3)
    if choice == 0:
        return t.upper()
    if choice == 1:
        return t.rstrip(".") + " ."
    return t.replace(" ", "  ", 1)


def _near_duplicates(b, rate, rng, ctx):
    src = b.iloc[_pick(len(b), rate, rng)].copy()
    shift = pd.to_timedelta(rng.integers(5, 600, size=len(src)), unit="s")
    src["created_date"] = (pd.to_datetime(src["created_date"], format=DATE_FMT) + shift).dt.strftime(DATE_FMT).str[:-3]
    src["descriptor"] = [_alter_text(str(t), rng) for t in src["descriptor"]]
    src["unique_key"] = src["unique_key"] + 900_000_000  # a new ticket for the same request
    out = pd.concat([b, src], ignore_index=True)
    return out, pd.Series([False] * len(b) + [True] * len(src)), False, {}


def _null_spike(b, rate, rng, ctx):
    b = b.copy()
    agencies = b["agency"].value_counts()
    agency = agencies.index[min(1, len(agencies) - 1)]  # a common but not the largest agency
    idx = b.index[b["agency"] == agency]
    hit = idx[rng.random(len(idx)) < 0.8]
    for c in ("resolution_description", "closed_date", "incident_zip"):
        b.loc[hit, c] = None
    return b, b.index.isin(hit), True, {"agency": agency, "rows_nulled": int(len(hit))}


def _closed_before_created(b, rate, rng, ctx):
    b = b.copy()
    i = b.index[_pick(len(b), rate, rng)]
    created = pd.to_datetime(b.loc[i, "created_date"], format=DATE_FMT)
    back = pd.to_timedelta(rng.integers(3600, 30 * 86400, size=len(i)), unit="s")
    b.loc[i, "closed_date"] = (created - back).dt.strftime(DATE_FMT).str[:-3].to_numpy()
    return b, b.index.isin(i), False, {}


def _zip_borough(b, rate, rng, ctx):
    b = b.copy()
    i = b.index[_pick(len(b), rate, rng)]
    zips_by_boro = ctx["zips_by_borough"]
    for j in i:
        others = [x for x in BOROUGHS if x != b.at[j, "borough"]]
        b.at[j, "incident_zip"] = _choice(rng, zips_by_boro[_choice(rng, others)])
    return b, b.index.isin(i), False, {}


def _complaint_descriptor(b, rate, rng, ctx):
    b = b.copy()
    i = b.index[_pick(len(b), rate, rng)]
    pairs = ctx["descriptors_by_type"]
    types = list(pairs)
    for j in i:
        other = _choice(rng, [t for t in types if t != b.at[j, "complaint_type"]])
        b.at[j, "descriptor"] = _choice(rng, pairs[other])
    return b, b.index.isin(i), False, {}


OPEN_TEXTS = ["The request is still open. An inspector has been assigned and will visit the location.",
              "This complaint has been received and is pending review by the agency.",
              "Your request is in progress; a crew is scheduled to respond."]


def _resolution_status(b, rate, rng, ctx):
    b = b.copy()
    i = b.index[_pick(len(b), rate, rng)]
    half = len(i) // 2
    b.loc[i[:half], "status"] = _choice(rng, ["Open", "In Progress"])            # status says open, text says done
    b.loc[i[half:], "resolution_description"] = [_choice(rng, OPEN_TEXTS) for _ in i[half:]]  # status Closed, text says open
    return b, b.index.isin(i), False, {}


FIRST = ["John", "Maria", "Wei", "Aisha", "Carlos", "Priya", "David", "Fatima", "Kevin", "Olga"]
LAST = ["Smith", "Garcia", "Chen", "Khan", "Rodriguez", "Patel", "Johnson", "Haddad", "O'Brien", "Ivanova"]


def _pii(b, rate, rng, ctx):
    b = b.copy()
    i = b.index[_pick(len(b), rate, rng)]
    kinds = []
    for j in i:
        f, l = _choice(rng, FIRST), _choice(rng, LAST)
        kind = _choice(rng, ["phone", "email", "name"])
        extra = {"phone": f" Caller can be reached at ({rng.integers(200, 999)}) 555-{rng.integers(1000, 9999)}.",
                 "email": f" Contact the complainant at {f.lower()}.{l.lower().replace(chr(39), '')}{rng.integers(10, 99)}@gmail.com.",
                 "name": f" Spoke with tenant {f} {l} in apartment {rng.integers(1, 20)}{_choice(rng, list('ABCD'))}."}[kind]
        b.at[j, "resolution_description"] = str(b.at[j, "resolution_description"]) + extra
        kinds.append(kind)
    return b, b.index.isin(i), False, {"kinds": {k: kinds.count(k) for k in set(kinds)}}


INJECTORS: dict[str, Callable] = {
    "renamed_or_dropped_column": _renamed_or_dropped, "type_change": _type_change,
    "date_format_switch": _date_format_switch, "lat_lon_swap": _lat_lon_swap,
    "exact_duplicates": _exact_duplicates, "near_duplicates": _near_duplicates,
    "null_spike_agency": _null_spike, "closed_before_created": _closed_before_created,
    "zip_borough_mismatch": _zip_borough, "complaint_descriptor_mismatch": _complaint_descriptor,
    "resolution_status_contradiction": _resolution_status, "pii_in_text": _pii,
}


def build_context(pool: pd.DataFrame) -> dict[str, Any]:
    """Vocabularies for realistic corruptions (taken from clean data)."""
    zips = {b: sorted(pool.loc[pool["borough"] == b, "incident_zip"].unique().tolist()) for b in BOROUGHS}
    top = pool["complaint_type"].value_counts().head(40).index
    desc = {t: pool.loc[pool["complaint_type"] == t, "descriptor"].value_counts().head(8).index.tolist() for t in top}
    return {"zips_by_borough": zips, "descriptors_by_type": desc}


def inject(batch: pd.DataFrame, problem: str, rate: float, seed: int, ctx: dict[str, Any]) -> tuple[pd.DataFrame, Labels]:
    rng = np.random.default_rng(seed)
    out, rows, batch_flag, info = INJECTORS[problem](batch, rate, rng, ctx)
    if rows is None:
        rows = pd.Series(False, index=out.index)
    rows = pd.Series(np.asarray(rows, dtype=bool), index=out.index)
    return out, Labels(problem, rows, bool(batch_flag), info)
