"""Task B1 — profile the raw 2023 NYC 311 data for quality problems that ALREADY exist.

    python -m project_b.profiling.profile

Answers two questions over all 3.2M rows of the verified snapshot:
  1. The 12 problem types named in the brief (a-l): does each one occur in the real data, and where it
     does, is it an error or explained behaviour?
  2. Which problems exist that are NOT among the 12?

The EDA notebook (eda.ipynb, next to this file) imports these checks and shows the evidence behind each
verdict, so the notebook and RESULTS_B.md always report the same numbers.
Output: results/project_b_profile.json — per check: count, % of all rows, verdict, best detector, a short
finding, a breakdown and up to 3 example records.
"""
from __future__ import annotations

import json
import logging
import re
import sys
import time
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from project_b.reference import (BOROUGHS, COLUMNS, DATE_FMT, EMAIL_RE, NAME_RE, NYC_BBOX, PHONE_RE,
                                 ZIP_PREFIX_BOROUGH, load_raw)
from shared.config import NYC311_RAW_DIR, RESULTS_DIR

log = logging.getLogger(__name__)
OUT = RESULTS_DIR / "project_b_profile.json"

CONFIRMED, POTENTIAL, LEGIT, NOT_FOUND = "Confirmed issue", "Potential issue", "Legitimate behaviour", "Not found"

# UTF-8 bytes read as Latin-1 (Â, Ã or â followed by a character in U+0080-U+00BF),
# or U+FFFD, the replacement character left when a byte could not be decoded at all.
MOJIBAKE_RE = "[\u00c2\u00c3\u00e2][\u0080-\u00bf]|\ufffd"
PLACEHOLDERS = {"descriptor": ["N/A"], "resolution_description": ["N/A", "N/A; SR auto closes"],
                "incident_zip": ["N/A", "NA", "na", "00000", "12345"]}
OPEN_STATUSES = ["Open", "In Progress", "Assigned", "Pending", "Started"]
CLOSED_WORDS = r"\b(?:closed|resolved|completed|no further action)\b"
# says the request IS already closed (past/present tense), not "will be" / "completed form"
ASSERTS_CLOSED = r"\b(?:has been|was|is now)(?: administratively)? (?:closed|resolved)\b"
FUTURE_WORK = r"\bwill (?:inspect|investigate|visit|review)\b|has been assigned|further investigation is required"
# ZIP/borough pairs that look wrong to a prefix rule but are real geography
GEOGRAPHY_EXCEPTIONS = {("10463", "MANHATTAN"): "Marble Hill: part of Manhattan, on the Bronx mainland",
                        ("11370", "BRONX"): "Rikers Island: Queens ZIP, Bronx borough"}
NULL_SPIKE_COLUMNS = ["closed_date", "descriptor", "incident_zip", "latitude", "resolution_description"]


def _b(x: Any) -> np.ndarray:
    """A boolean mask as a numpy array, with missing values counted as False."""
    if isinstance(x, pd.Series):
        return x.fillna(False).astype(bool).to_numpy()
    return np.asarray(x, dtype=bool)


@dataclass
class Data:
    """The raw frame plus parsed columns and masks that several checks share. Raw columns are never changed."""
    df: pd.DataFrame
    created: pd.Series
    closed: pd.Series
    hours: pd.Series            # closed - created, in hours (NaN when not closed)
    lat: pd.Series
    lon: pd.Series
    zip: pd.Series
    res: pd.Series              # resolution_description with missing as ""
    hpd_batch: np.ndarray       # HPD rows in Title Case: the HPD part of the November back-fill, see new_issues()
    backfill: np.ndarray        # rows keyed in the 13-16 Nov 2023 back-fill (HPD, DEP, DOB), see new_issues()
    street_light_pending: np.ndarray
    entry_lag_days: pd.Series   # estimated days between created_date and entry into the system

    @property
    def n(self) -> int:
        return len(self.df)


def prepare(df: pd.DataFrame) -> Data:
    created = pd.to_datetime(df["created_date"], format=DATE_FMT, errors="coerce")
    closed = pd.to_datetime(df["closed_date"], format=DATE_FMT, errors="coerce")
    hpd_batch = _b((df["agency"] == "HPD") & ~df["complaint_type"].str.isupper())
    lag = entry_lag(df, created)
    return Data(
        df=df, created=created, closed=closed,
        hours=(closed - created).dt.total_seconds() / 3600,
        lat=pd.to_numeric(df["latitude"], errors="coerce").astype("float64"),
        lon=pd.to_numeric(df["longitude"], errors="coerce").astype("float64"),
        zip=df["incident_zip"], res=df["resolution_description"].fillna(""),
        hpd_batch=hpd_batch, backfill=backfill(df, hpd_batch, lag),
        street_light_pending=_b((df["complaint_type"] == "Street Light Condition") & (df["status"] == "Pending")),
        entry_lag_days=lag,
    )


def backfill(df: pd.DataFrame, hpd_batch: np.ndarray, lag: pd.Series) -> np.ndarray:
    """Rows entered long after their created_date whose keys fall inside the HPD Title-case batch's key range:
    one back-fill that also carried DEP and DOB rows, keyed between ordinary requests of the same days."""
    keys = pd.to_numeric(df["unique_key"], errors="coerce").to_numpy()
    if not hpd_batch.any():
        return np.zeros(len(df), dtype=bool)
    in_range = (keys >= keys[hpd_batch].min()) & (keys <= keys[hpd_batch].max())
    return (hpd_batch | _b(lag > 30)) & in_range


def entry_lag(df: pd.DataFrame, created: pd.Series) -> pd.Series:
    """unique_key is issued in time order, so it works as a clock. Interpolate each key against the median
    key of each created day to estimate when the record entered the system; lag = entry day - created day."""
    keys = pd.to_numeric(df["unique_key"], errors="coerce").astype("float64").to_numpy()
    day = ((created - pd.Timestamp("2023-01-01")).dt.days).to_numpy()
    median_key = pd.Series(keys).groupby(day).median().sort_index()
    rate = (median_key.iloc[-1] - median_key.iloc[0]) / (median_key.index[-1] - median_key.index[0])
    entry_day = np.interp(keys, median_key.to_numpy(), median_key.index.to_numpy().astype(float))
    beyond = keys > median_key.iloc[-1]                  # keys issued after 2023: extrapolate at the same rate
    entry_day[beyond] = median_key.index[-1] + (keys[beyond] - median_key.iloc[-1]) / rate
    return pd.Series(entry_day - day, index=df.index)


def finding(d: Data, title: str, mask_or_count: Any, verdict: str, check: str, summary: str,
            cols: tuple[str, ...] = (), breakdown: dict | None = None, example_mask: Any = None,
            **extra: Any) -> dict[str, Any]:
    """One profiled check. Keys starting with '_' (the row mask) stay in memory and are not written to JSON.
    example_mask narrows the 3 examples to the typical case (e.g. the dominant agency) when given."""
    mask = None if np.isscalar(mask_or_count) else _b(mask_or_count)
    count = int(mask.sum()) if mask is not None else int(mask_or_count)
    show = mask
    if mask is not None and example_mask is not None and (mask & _b(example_mask)).any():
        show = mask & _b(example_mask)
    examples = (d.df.loc[show, ["unique_key", *cols]].head(3).astype(str).to_dict("records")
                if mask is not None and cols else [])
    return {"title": title, "count": count, "pct": round(100 * count / d.n, 3), "verdict": verdict,
            "check": check, "summary": summary, "breakdown": breakdown or {}, "examples": examples,
            "_mask": mask, **extra}


def _top(s: pd.Series, k: int = 5) -> dict[str, int]:
    return {str(i): int(v) for i, v in s.value_counts().head(k).items()}


# ------------------------------------------------------------------ the 12 problem types (a-l)
def known_problem_types(d: Data) -> dict[str, dict[str, Any]]:
    df, n = d.df, d.n
    out: dict[str, dict[str, Any]] = {}

    # a) renamed or dropped column: every daily file must carry exactly the reference columns
    daily = sorted(NYC311_RAW_DIR.glob("*.parquet")) if NYC311_RAW_DIR.exists() else []
    if daily:
        import pyarrow.parquet as pq
        bad_files = [p.name for p in daily if pq.read_schema(p).names != COLUMNS]
    else:
        bad_files = []
    missing_cols = [c for c in COLUMNS if c not in df.columns]
    out["renamed_or_dropped_column"] = finding(
        d, "a) Renamed or dropped column", len(bad_files) + len(missing_cols), NOT_FOUND, "Rule (schema)",
        f"All {len(daily)} daily files carry exactly the 12 expected columns.",
        breakdown={"daily_files_checked": len(daily), "files_with_other_columns": bad_files, "missing_columns": missing_cols})

    # b) column type change: does every value parse as its column's type?
    unparseable = {
        "unique_key (8 digits)": int((~_b(df["unique_key"].str.fullmatch(r"\d{8}"))).sum()),
        "created_date": int((df["created_date"].notna() & d.created.isna()).sum()),
        "closed_date": int((df["closed_date"].notna() & d.closed.isna()).sum()),
        "latitude": int((df["latitude"].notna() & d.lat.isna()).sum()),
        "longitude": int((df["longitude"].notna() & d.lon.isna()).sum()),
        "incident_zip (5 digits)": int((d.zip.notna() & ~_b(d.zip.str.fullmatch(r"\d{5}"))).sum()),
    }
    out["type_change"] = finding(
        d, "b) Column type change", sum(unparseable.values()), NOT_FOUND, "Rule (schema / parse)",
        "Every value parses as its column's type. The only exceptions are 3 ZIPs written as 'N/A', 'NA' and "
        "'na', which are placeholders (see new issues), not a type change.", breakdown=unparseable)

    # c) date format switch: one shape for every timestamp (digits replaced by 'd')
    shapes = {c: _top(df[c].dropna().str.replace(r"\d", "d", regex=True)) for c in ["created_date", "closed_date"]}
    switched = sum(sum(v.values()) - max(v.values()) for v in shapes.values())
    out["date_format_switch"] = finding(
        d, "c) Date format switch", switched, NOT_FOUND, "Rule (format)",
        "One timestamp format throughout. What does vary is precision: some sources store dates only or whole "
        "minutes (see new issues).", breakdown=shapes)

    # d) latitude/longitude swapped, or outside New York
    lat_ok = d.lat.between(*NYC_BBOX["lat"]); lon_ok = d.lon.between(*NYC_BBOX["lon"])
    swapped = d.lat.between(*NYC_BBOX["lon"]) & d.lon.between(*NYC_BBOX["lat"])
    outside = d.lat.notna() & ~(lat_ok & lon_ok)
    out["lat_lon_swap"] = finding(
        d, "d) Latitude and longitude swapped", swapped, NOT_FOUND, "Rule (bounding box)",
        "No swapped pairs and no coordinates outside the NYC bounding box; latitude and longitude are always "
        "missing together.", breakdown={"outside_bbox": int(outside.sum()),
                                         "only_one_of_lat_lon": int((d.lat.isna() != d.lon.isna()).sum())})

    # e) exact duplicates
    out["exact_duplicates"] = finding(
        d, "e) Exact duplicates", df[COLUMNS].duplicated(), NOT_FOUND, "Rule",
        "No row repeats in full and every unique_key is distinct.",
        breakdown={"duplicate_unique_key": int(df["unique_key"].duplicated().sum())})

    # f) near-duplicates: identical in every column except unique_key
    key_less = [c for c in COLUMNS if c != "unique_key"]
    in_group = df.duplicated(subset=key_less, keep=False).to_numpy()
    extra_copy = df.duplicated(subset=key_less, keep="first").to_numpy()
    grp = df.loc[in_group, key_less].groupby(key_less, dropna=False).ngroup()
    keys = pd.to_numeric(df.loc[in_group, "unique_key"]).astype("int64")
    by_group = keys.groupby(grp.to_numpy())
    gap = by_group.max() - by_group.min()           # how far apart the copies' keys were issued
    out["near_duplicates"] = finding(
        d, "f) Near-duplicates", extra_copy, POTENTIAL, "Rule (candidates); needs more columns to confirm",
        "Rows identical in all 11 other columns, down to the second. 91% are HPD and their keys were issued "
        "hours apart, so most look like separate requests the system created together, not double submissions.",
        cols=("created_date", "agency", "complaint_type", "descriptor"),
        breakdown={"rows_in_groups": int(in_group.sum()), "groups": int(grp.nunique()),
                   "by_agency": _top(df.loc[in_group, "agency"]),
                   "median_key_gap": float(gap.median()), "groups_with_key_gap_le_5": int((gap <= 5).sum())})

    # g) null spike in one agency: weekly missing-value rate vs that agency's own typical week (robust z)
    week = d.created.dt.to_period("W").dt.start_time
    nulls = df[NULL_SPIKE_COLUMNS].isna()
    rate = nulls.groupby([df["agency"], week]).mean()
    size = df.groupby([df["agency"], week]).size()
    spikes, spike_rows = [], np.zeros(n, dtype=bool)
    for col in NULL_SPIKE_COLUMNS:
        r = rate[col]
        med = r.groupby(level=0).transform("median")
        mad = (r - med).abs().groupby(level=0).transform("median")
        z = (r - med) / (1.4826 * mad.clip(lower=0.01))
        flagged = r[(z > 5) & (r - med > 0.2) & (size >= 50)]
        for agency, wks in flagged.groupby(level=0):
            in_weeks = _b(df["agency"] == agency) & week.isin(wks.index.get_level_values(1)).to_numpy()
            rows = in_weeks & nulls[col].to_numpy()
            spike_rows |= rows
            spikes.append({"agency": str(agency), "column": col, "weeks": int(len(wks)),
                           "first_week": str(wks.index.get_level_values(1).min().date()),
                           "last_week": str(wks.index.get_level_values(1).max().date()),
                           "flagged_weeks": [str(w.date()) for w in wks.index.get_level_values(1)],
                           "peak_null_pct": round(100 * float(wks.max()), 1),
                           "typical_null_pct": round(100 * float(med.loc[agency].iloc[0]), 1),
                           "null_rows": int(rows.sum()),
                           "share_still_open_pct": round(100 * float(_b(df["status"].isin(OPEN_STATUSES))[rows].mean()), 1),
                           "share_in_backfill_pct": round(100 * float(d.backfill[rows].mean()), 1)})
    out["null_spike_agency"] = finding(
        d, "g) Null spike in one agency", spike_rows, CONFIRMED, "Statistics (per-agency weekly null rate)",
        "Three agencies spike. HPD's and DEP's missing resolution text is the November back-fill of flood-period "
        "requests, which arrived without it (a real defect). EDC's helicopter-noise requests are still In Progress "
        "for whole weeks, so their missing closing data is correct.",
        breakdown={"spikes": spikes})

    # h) closed before created, split into causes (each row counted once, in this order)
    neg = _b(d.hours < 0)
    closed_midnight = _b(d.closed == d.closed.dt.normalize())
    causes = {
        "DOT street-light 'Pending': closed_date holds an earlier date": d.street_light_pending,
        "HPD rows of the November back-fill: closing time stored as midnight": d.hpd_batch,
        "Daylight saving: clock went back on 2023-11-05 01:00-01:59":
            _b(d.created.between("2023-11-05 01:00:00", "2023-11-05 01:59:59")),
        "Closing time truncated to the minute": _b(d.closed.dt.floor("min") == d.created.dt.floor("min")),
        "Closing date stored without a time (same day)":
            closed_midnight & _b(d.closed.dt.normalize() == d.created.dt.normalize()),
    }
    remaining, split = neg.copy(), {}
    for label, cond in causes.items():
        split[label] = int((remaining & cond).sum())
        remaining &= ~cond
    split["Unexplained"] = int(remaining.sum())
    out["closed_before_created"] = finding(
        d, "h) Closed date earlier than created date", neg, CONFIRMED, "Rule, with the exceptions built in",
        f"{int(neg.sum()):,} rows, but only {split['Unexplained']} have no explanation: "
        f"{list(split.values())[0]:,} are one DOT workflow, {list(split.values())[1]} HPD rows of the November back-fill, "
        "the rest daylight saving or timestamp precision.",
        cols=("created_date", "closed_date", "agency", "status"), breakdown=split,
        unexplained=int(remaining.sum()), _unexplained_mask=remaining)

    # i) ZIP inconsistent with borough: the prefix rule, then known geography
    zip_borough = d.zip.str.slice(0, 3).map(ZIP_PREFIX_BOROUGH)
    known = _b(df["borough"].isin(BOROUGHS))
    mismatch = known & _b(zip_borough.notna()) & _b(zip_borough.astype(object) != df["borough"].astype(object))
    exception = np.zeros(n, dtype=bool)
    for (z, b) in GEOGRAPHY_EXCEPTIONS:
        exception |= _b((d.zip == z) & (df["borough"] == b))
    zip_dummy = _b(d.zip.isin(PLACEHOLDERS["incident_zip"]))
    outside_nyc = _b(d.zip.str.fullmatch(r"\d{5}")) & _b(zip_borough.isna()) & ~zip_dummy
    out["zip_borough_mismatch"] = finding(
        d, "i) ZIP code inconsistent with borough", mismatch, POTENTIAL, "Rule + reference table with exceptions",
        f"The prefix rule flags {int(mismatch.sum()):,} rows, but {int((mismatch & exception).sum()):,} are "
        f"real geography (Marble Hill, Rikers Island). {int((mismatch & ~exception).sum())} border-ZIP rows remain.",
        cols=("incident_zip", "borough"),
        breakdown={"flagged_by_prefix_rule": int(mismatch.sum()),
                   "real_geography": {GEOGRAPHY_EXCEPTIONS[k]: int(_b((d.zip == k[0]) & (df["borough"] == k[1])).sum())
                                      for k in GEOGRAPHY_EXCEPTIONS},
                   "remaining_border_zips": int((mismatch & ~exception).sum()),
                   "zip_outside_nyc": int(outside_nyc.sum()),
                   "zip_outside_nyc_by_agency": _top(df.loc[outside_nyc, "agency"])},
        remaining=int((mismatch & ~exception).sum()), _remaining_mask=mismatch & ~exception)

    # j) complaint type inconsistent with descriptor: P(descriptor | complaint_type) from the data
    pairs = df[["complaint_type", "descriptor"]].dropna().value_counts().rename("n").reset_index()
    pairs["type_total"] = pairs.groupby("complaint_type")["n"].transform("sum")
    pairs["p"] = pairs["n"] / pairs["type_total"]
    rare = pairs[(pairs["p"] < 0.001) & (pairs["n"] <= 5) & (pairs["type_total"] >= 1000)]
    pair_rows = _b((df["complaint_type"] + " || " + df["descriptor"]).isin(rare["complaint_type"] + " || " + rare["descriptor"]))
    out["complaint_descriptor_mismatch"] = finding(
        d, "j) Complaint type inconsistent with descriptor", pair_rows, POTENTIAL, "Statistics (candidates) + LLM (judgement)",
        f"{len(rare)} combinations are very rare within a well-populated type (P < 0.1%, at most 5 rows). Most "
        "are real but rare sub-categories; a few look mis-filed. Deciding which needs meaning, not counts.",
        cols=("complaint_type", "descriptor"),
        breakdown={"rare_pairs": int(len(rare)),
                   "examples": rare.sort_values("p").head(8)[["complaint_type", "descriptor", "n"]].astype(str).to_dict("records")})

    # k) resolution text contradicting status: a keyword rule, then what the texts really say
    open_type = _b(df["status"].isin(OPEN_STATUSES))
    keyword = open_type & _b(d.res.str.contains(CLOSED_WORDS, case=False, regex=True))
    genuine = keyword & _b(d.res.str.contains(ASSERTS_CLOSED, case=False, regex=True))
    closed_future = _b(df["status"] == "Closed") & _b(d.res.str.contains(FUTURE_WORK, case=False, regex=True))
    hits = (pd.DataFrame({"status": df.loc[keyword, "status"].astype(str), "agency": df.loc[keyword, "agency"].astype(str),
                          "text": d.res[keyword].str.slice(0, 90).astype(str)})
            .value_counts().rename("rows").reset_index())
    out["resolution_status_contradiction"] = finding(
        d, "k) Resolution description contradicting status", genuine, CONFIRMED, "LLM on candidates (keyword rule is ~0.5% precise)",
        f"A keyword rule flags {int(keyword.sum()):,} open requests whose text says closed/resolved/completed; "
        f"only {int(genuine.sum())} really say the request is closed. The rest are future tense, conditionals or "
        "'the completed form'.", cols=("status", "agency", "resolution_description"),
        breakdown={"keyword_rule_hits": int(keyword.sum()), "genuine": int(genuine.sum()),
                   "keyword_rule_precision_pct": round(100 * genuine.sum() / max(keyword.sum(), 1), 1),
                   "hits_by_template": hits.to_dict("records"),
                   "distinct_resolution_texts": int(df["resolution_description"].nunique()),
                   "closed_but_text_describes_future_work": int(closed_future.sum())},
        _keyword_mask=keyword, _closed_future_mask=closed_future)

    # l) personal data in free text: pattern matches, then how often each match repeats
    phone_rows = _b(d.res.str.contains(PHONE_RE, regex=True))
    email_rows = _b(d.res.str.contains(EMAIL_RE, regex=True))
    name_rows = _b(d.res.str.contains(NAME_RE, regex=True))
    phones = d.res[phone_rows].str.extractall("(" + PHONE_RE + ")")[0].value_counts()
    emails = d.res[email_rows].str.extractall("(" + EMAIL_RE + ")")[0].value_counts()
    mask_num = lambda s: re.sub(r"\d{4}\b", "XXXX", s)
    out["pii_in_text"] = finding(
        d, "l) Personal data in free text", 0, NOT_FOUND, "Rule + frequency allow-list",
        f"Phone patterns match {int(phone_rows.sum()):,} rows, but these are {len(phones)} numbers, all agency or "
        f"referral hotlines repeated inside templates; e-mails are {len(emails)} government addresses; the name "
        f"pattern's {int(name_rows.sum())} hits are 'contact National Grid' and 'contact Con Ed'. No personal data.",
        breakdown={"phone_rows": int(phone_rows.sum()), "distinct_numbers": int(len(phones)),
                   "numbers_seen_lt_5_times": int((phones < 5).sum()),
                   "top_numbers_masked": {mask_num(k): int(v) for k, v in phones.head(5).items()},
                   "email_rows": int(email_rows.sum()), "distinct_emails": int(len(emails)),
                   "email_domains": sorted({e.split("@")[1].rstrip(".Â") for e in emails.index}),
                   "descriptor_phone_rows": int(_b(df["descriptor"].str.contains(PHONE_RE, regex=True)).sum()),
                   "name_pattern_rows": int(name_rows.sum())})
    return out


# ------------------------------------------------------------------ problems found beyond the 12
def new_issues(d: Data) -> dict[str, dict[str, Any]]:
    df = d.df
    out: dict[str, dict[str, Any]] = {}

    moji = _b(d.res.str.contains(MOJIBAKE_RE, regex=True))
    texts = df.loc[moji, "resolution_description"].value_counts()
    repairable = sum(1 for t in texts.index if _repairs(t))
    seqs = df.loc[moji, "resolution_description"].str.findall(r"[ÂÃâ][\x80-\xbf]{1,2}").explode().value_counts()
    # one before/after pair, with the broken bytes written as escapes so they stay visible in a report
    sample = texts.index[0]
    at = re.search(MOJIBAKE_RE, sample).start()
    window = sample[max(0, at - 20):at + 12]
    example_repair = {"broken": window.encode("unicode_escape").decode("ascii"),
                      "repaired": window.encode("latin-1").decode("utf-8", errors="replace")}
    out["mojibake"] = finding(
        d, "Mojibake: UTF-8 text decoded as Latin-1", moji, CONFIRMED, "Rule (signature regex) + exact repair",
        f"{len(texts)} template texts, each repaired exactly by re-encoding as Latin-1 and decoding as UTF-8.",
        cols=("agency", "resolution_description"),
        breakdown={"distinct_texts": int(len(texts)), "repairable_texts": int(repairable),
                   "sequences": {repr(k): int(v) for k, v in seqs.items()}, "by_agency": _top(df.loc[moji, "agency"], 6),
                   "old_pattern_rows": int(_b(d.res.str.contains("â\u0080", regex=False)).sum())},
        example_repair=example_repair)

    placeholder = np.zeros(d.n, dtype=bool)
    counts = {}
    for col, values in PLACEHOLDERS.items():
        for v in values:
            m = _b(df[col] == v)
            counts[f"{col} = '{v}'"] = int(m.sum())
            placeholder |= m
    out["placeholder_values"] = finding(
        d, "Placeholder strings instead of missing values", placeholder, CONFIRMED, "Rule (placeholder list)",
        "'N/A' descriptors (NYPD, DHS), 'N/A' resolutions (DSNY) and dummy ZIPs such as '12345'. A null check "
        "sees none of them as missing.", cols=("agency", "descriptor", "incident_zip"),
        breakdown={k: v for k, v in counts.items() if v})

    closed_no_date = _b(df["status"] == "Closed") & df["closed_date"].isna().to_numpy()
    out["closed_without_closed_date"] = finding(
        d, "Status Closed but no closed_date", closed_no_date, CONFIRMED, "Rule + per-agency rate",
        "Almost all DHS 'Homeless Person Assistance': about half of that type's closed requests have no closing time.",
        cols=("agency", "complaint_type", "status"), example_mask=df["agency"] == "DHS",
        breakdown=_top(df.loc[closed_no_date, "agency"].astype(str) + " / " + df.loc[closed_no_date, "complaint_type"].astype(str)))

    hpd = _b(df["agency"] == "HPD")
    b, fill = d.hpd_batch, d.backfill
    keys = pd.to_numeric(df["unique_key"], errors="coerce").to_numpy()
    in_range = (keys >= keys[fill].min()) & (keys <= keys[fill].max())
    keyed_with = d.created[in_range & ~fill]     # ordinary requests given keys in the same range: when the load ran
    made = d.created[fill]
    c_from, c_to = made.quantile(0.005).normalize(), made.max().normalize()
    no_text = df["resolution_description"].isna().to_numpy()
    fill_agencies = _top(df.loc[fill, "agency"])
    day = lambda t: f"{t.day} {t:%b}"
    span = lambda a, b: f"{a.day} to {day(b)} {b.year}" if (a.year, a.month) == (b.year, b.month) else f"{day(a)} to {day(b)} {b.year}"
    out["november_backfill"] = finding(
        d, "November back-fill of flood-period requests", fill, CONFIRMED,
        "Statistics (unique_key as a clock) + format mix per agency",
        f"{int(fill.sum()):,} requests, almost all created {span(c_from, c_to)} (the flash flood and the week after), "
        f"were keyed {span(keyed_with.min(), keyed_with.max())}, about six weeks late: "
        + ", ".join(f"{v:,} {k}" for k, v in fill_agencies.items()) + ". "
        + ("None of them has" if no_text[fill].all() else f"{100 * no_text[fill].mean():.0f}% have no") + " resolution "
        "text, and HPD's arrived in Title Case (every other HPD row is UPPER CASE) with closing dates without a time.",
        cols=("agency", "created_date", "complaint_type", "descriptor", "closed_date"),
        example_mask=b & _b(d.created >= c_from),
        breakdown={"by_agency": fill_agencies,
                   "created_window": [str(c_from.date()), str(c_to.date())],
                   "created_before_window": int((made < c_from).sum()),
                   "keyed_alongside_requests_created": [str(keyed_with.min()), str(keyed_with.max())],
                   "median_entry_lag_days": round(float(d.entry_lag_days[fill].median()), 1),
                   "resolution_missing_pct": {a: round(100 * float(no_text[fill & _b(df["agency"] == a)].mean()), 1)
                                              for a in fill_agencies},
                   "hpd_title_case_rows": int(b.sum()), "other_hpd_rows_upper_case": int((hpd & ~b).sum()),
                   "hpd_closing_time_midnight_pct": round(100 * float(
                       _b(d.closed == d.closed.dt.normalize())[b & df["closed_date"].notna().to_numpy()].mean()), 1),
                   "hpd_in_progress_pct": round(100 * float(_b(df["status"] == "In Progress")[b].mean()), 1)})

    late = _b(d.entry_lag_days > 30) & ~fill
    lag_by_agency = sorted(d.entry_lag_days[late].groupby(df.loc[late, "agency"].astype(str)), key=lambda kv: -len(kv[1]))
    top_two = " and ".join(a for a, _ in lag_by_agency[:2])
    out["late_entries"] = finding(
        d, "Other rows entered more than 30 days after created_date", late, POTENTIAL, "Statistics (unique_key as a clock)",
        f"Outside the back-fill, {int(late.sum())} rows were keyed more than 30 days after their created_date, mostly "
        f"{top_two}, some a year late. created_date records when the problem was reported, not when the record arrived.",
        cols=("agency", "complaint_type", "created_date"), example_mask=df["agency"] == lag_by_agency[0][0],
        breakdown={"by_agency": {a: {"rows": int(len(v)), "median_lag_days": round(float(v.median()), 1)}
                                 for a, v in lag_by_agency[:5]},
                   "typical_lag_days_p50_p99": [round(float(q), 1) for q in d.entry_lag_days.quantile([.5, .99])]})

    xy = df["latitude"] + "," + df["longitude"]
    pair_counts = xy.value_counts()
    hotspots = pair_counts[pair_counts >= 1000]
    on_hot = _b(xy.isin(hotspots.index))
    drug = _b(df["complaint_type"] == "Drug Activity")
    queens = _b(df["borough"] == "QUEENS")
    masked = drug & on_hot & queens
    out["masked_coordinates"] = finding(
        d, "Default or masked coordinates (Queens 'Drug Activity')", masked, POTENTIAL, "Statistics (exact-point frequency)",
        "Most Drug Activity complaints sit on a few exact points, almost all in Queens, while elsewhere they are "
        "spread normally: the location looks replaced by a fixed point.",
        cols=("complaint_type", "borough", "latitude", "longitude"),
        breakdown={"points_with_1000_plus_rows": int(len(hotspots)), "rows_on_those_points": int(hotspots.sum()),
                   "drug_activity_on_points_pct": round(100 * float(on_hot[drug].mean()), 1),
                   "drug_activity_on_points_by_borough": _top(df.loc[drug & on_hot, "borough"])})

    created_midnight = _b(d.created == d.created.dt.normalize())
    closed_midnight = _b(d.closed == d.closed.dt.normalize())
    date_only = (created_midnight | closed_midnight) & ~b
    out["date_only_timestamps"] = finding(
        d, "Date-only timestamps (time stored as 00:00:00)", date_only, POTENTIAL, "Statistics (share of midnight values per agency)",
        "The date is right but the time of day is unknown, so durations and hour-of-day analysis are off by up to a day.",
        cols=("agency", "created_date", "closed_date"),
        breakdown={"created_at_midnight": int(created_midnight.sum()),
                   "created_at_midnight_top": _top(df.loc[created_midnight, "agency"].astype(str) + " / " + df.loc[created_midnight, "complaint_type"].astype(str), 3),
                   "closed_at_midnight_by_agency": _top(df.loc[closed_midnight & ~b, "agency"])})

    sec_zero = _b(d.created.dt.second == 0)
    share = pd.Series(sec_zero).groupby(df["agency"].to_numpy()).mean()
    minute_sources = share[share > 0.10].index
    minute = sec_zero & _b(df["agency"].isin(minute_sources))
    out["minute_precision"] = finding(
        d, "Minute-precision timestamps", minute, LEGIT, "Statistics (share of :00 seconds per agency)",
        "Some sources record time to the minute (1.7% of times would end in :00 by chance). Not an error, but "
        "duplicate and duration checks must allow for it.", cols=("agency", "created_date"),
        breakdown={k: round(100 * float(v), 1) for k, v in share.sort_values(ascending=False).head(4).items()})

    dob_open = _b((df["agency"] == "DOB") & df["status"].isin(["Open", "Assigned"]) & df["closed_date"].notna())
    other_open = (_b(df["status"].isin(OPEN_STATUSES)) & df["closed_date"].notna().to_numpy()
                  & ~d.street_light_pending & ~dob_open)
    out["open_with_closed_date"] = finding(
        d, "Open status but a closed_date is set (outside the street-light workflow)", dob_open | other_open, POTENTIAL,
        "Rule + documentation", "Every open DOB request has a closed_date, usually its creation day: 311 closes its "
        "own ticket when it hands the case to DOB, while status follows DOB.", cols=("agency", "status", "closed_date"),
        breakdown={"DOB hand-off": int(dob_open.sum()), "other agencies": int(other_open.sum())})

    unspecified_status = _b(df["status"] == "Unspecified")
    out["status_unspecified"] = finding(
        d, "Status 'Unspecified'", unspecified_status, POTENTIAL, "Rule (+ the text tells the real status)",
        "Mostly DSNY; nearly all have a closed_date and a text describing finished work.",
        cols=("agency", "closed_date", "resolution_description"),
        breakdown={"by_agency": _top(df.loc[unspecified_status, "agency"]),
                   "with_closed_date": int((unspecified_status & df["closed_date"].notna().to_numpy()).sum())})

    zero = _b(d.hours == 0)
    out["zero_duration"] = finding(
        d, "Closed in the same second as created", zero, POTENTIAL, "Rule + per-agency share",
        "Concentrated in inspection-type complaints (DOHMH rodents, DOT street lights) whose texts state an "
        "outcome: likely records entered after the work, so their durations are meaningless.",
        cols=("agency", "complaint_type", "created_date"),
        breakdown=_top(df.loc[zero, "agency"].astype(str) + " / " + df.loc[zero, "complaint_type"].astype(str)))

    test = _b(df["complaint_type"] == "ZTESTINT")
    internal = _b(df["complaint_type"].isin(["Internal Code", "SRDE", "DSNY Internal"])) | _b(
        df["descriptor"].str.contains("internal use only", case=False, regex=False))
    out["test_records"] = finding(
        d, "Test records in production data", test, CONFIRMED, "Rule", "DEP '311 Integration Test' records.",
        cols=("agency", "complaint_type", "resolution_description"), breakdown={"internal_use_categories": int(internal.sum())})

    per_second = df["closed_date"].dropna().value_counts()
    bulk_values = per_second[(per_second >= 1000) & ~per_second.index.str.endswith("T00:00:00.000")]
    bulk = _b(df["closed_date"].isin(bulk_values.index))
    out["bulk_closure"] = finding(
        d, "Bulk administrative closure", bulk, LEGIT, "Statistics (rows per closing second)",
        "Thousands of requests created across the year, closed within two seconds by a batch job. Their "
        "durations measure the batch, not the work.", cols=("agency", "complaint_type", "created_date", "closed_date"),
        breakdown={"closing_seconds": {str(k): int(v) for k, v in bulk_values.items()},
                   "by_agency_type": _top(df.loc[bulk, "agency"].astype(str) + " / " + df.loc[bulk, "complaint_type"].astype(str), 3)})

    daily = d.created.dt.normalize().value_counts().sort_index()
    robust_z = lambda x: (x - x.median()) / (1.4826 * (x - x.median()).abs().median())
    z = robust_z(daily)
    spike_days = z[z > 3.5]
    live = daily.sub(d.created[fill].dt.normalize().value_counts(), fill_value=0)   # without the back-fill
    live_z = robust_z(live)
    top = daily.idxmax()
    out["volume_spike"] = finding(
        d, "Daily volume spike", _b(d.created.dt.normalize().isin(spike_days.index)), LEGIT,
        "Statistics (robust z-score of daily volume)",
        f"{day(top)} 2023, New York's flash flood, and the Monday after it. {int(daily[top] - live[top]):,} of the "
        f"{int(daily[top]):,} requests on {day(top)} arrived in the November back-fill; without them it is "
        + ("still the busiest day of the year" if live.idxmax() == top else "no longer the busiest day")
        + f", but its robust z drops from {z[top]:.1f} to {live_z[top]:.1f}.",
        breakdown={str(k.date()): {"rows": int(daily[k]), "robust_z": round(float(v), 1),
                                   "backfilled_rows": int(daily[k] - live[k]),
                                   "robust_z_without_backfill": round(float(live_z[k]), 1)}
                   for k, v in spike_days.items()} | {"median_day": int(daily.median())})

    out["missing_coordinates"] = finding(
        d, "Missing coordinates", d.lat.isna() | d.lon.isna(), POTENTIAL, "Rule + per-type baseline",
        "Structural for Highway Condition (no single address); a geocoding gap for Street Condition and others.",
        cols=("agency", "complaint_type"), breakdown=_top(df.loc[_b(d.lat.isna()), "complaint_type"]))
    unspecified_borough = _b(df["borough"] == "Unspecified")
    out["borough_unspecified"] = finding(
        d, "Borough 'Unspecified'", unspecified_borough, POTENTIAL, "Rule",
        "A placeholder; part of these rows still have coordinates, so the borough could be recovered.",
        cols=("agency", "complaint_type", "incident_zip"),
        breakdown={"with_coordinates": int((unspecified_borough & d.lat.notna().to_numpy()).sum())})
    return out


def _repairs(text: str) -> bool:
    try:
        text.encode("latin-1").decode("utf-8")
        return True
    except (UnicodeEncodeError, UnicodeDecodeError):
        return False


def profile(df: pd.DataFrame) -> dict[str, Any]:
    """Run every check. Returns plain data plus, under '_data', the parsed columns the notebook reuses."""
    d = prepare(df)
    return {"rows": d.n, "columns": COLUMNS,
            "null_counts": {c: int(df[c].isna().sum()) for c in COLUMNS},
            "status_values": _top(df["status"], 10),
            "n_agencies": int(df["agency"].nunique()), "n_complaint_types": int(df["complaint_type"].nunique()),
            "known_problem_types": known_problem_types(d), "new_issues": new_issues(d), "_data": d}


def to_json(rep: dict[str, Any]) -> dict[str, Any]:
    """Drop in-memory-only keys (those starting with '_')."""
    if isinstance(rep, dict):
        return {k: to_json(v) for k, v in rep.items() if not str(k).startswith("_")}
    return rep


def main() -> int:
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    t0 = time.perf_counter()
    rep = to_json(profile(load_raw()))
    rep["profile_seconds"] = round(time.perf_counter() - t0, 1)
    OUT.write_text(json.dumps(rep, indent=1, default=str, ensure_ascii=False))
    for part in ("known_problem_types", "new_issues"):
        print(f"\n{part}")
        for v in rep[part].values():
            print(f"  {v['title'][:62]:<62} {v['count']:>10,}  {v['pct']:>7}%  {v['verdict']}")
    print(f"\nprofiled {rep['rows']:,} rows in {rep['profile_seconds']} s -> {OUT}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
