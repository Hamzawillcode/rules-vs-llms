"""(b) Statistical / ML detectors — learned from a clean reference sample, one per problem type.

`fit_reference(clean, raw_sample)` learns everything once (seconds); detectors then score batches.
Each alert reports the score and the threshold, so it is explainable but probabilistic.
"""
from __future__ import annotations

import math
import re
from collections import Counter
from dataclasses import dataclass, field
from typing import Any, Callable

import numpy as np
import pandas as pd
from sklearn.ensemble import IsolationForest
from sklearn.feature_extraction.text import TfidfVectorizer
from sklearn.linear_model import LogisticRegression

from project_b.detectors.base import COLUMNS, Detection, col, has_columns
from project_b.reference import DATE_FMT, EMAIL_RE, PHONE_RE
from shared.config import RANDOM_SEED

OPEN_STATUSES = {"Open", "In Progress", "Assigned", "Pending", "Started"}
TOKEN_RE = re.compile(r"[A-Za-z']+")


def _signature(v: Any) -> str:
    return re.sub(r"\d", "d", str(v))


@dataclass
class Reference:
    fingerprints: dict[str, set] = field(default_factory=dict)
    value_types: dict[str, str] = field(default_factory=dict)
    date_signatures: set = field(default_factory=set)
    iso_forest: Any = None
    lat_med: float = 0.0
    lat_mad: float = 1.0
    lon_med: float = 0.0
    lon_mad: float = 1.0
    agency_null_rate: dict[str, float] = field(default_factory=dict)
    global_null_rate: float = 0.0
    log_dur_q001: float = 0.0
    p_boro_given_zip: dict[str, dict[str, float]] = field(default_factory=dict)
    p_desc_given_type: dict[str, dict[str, float]] = field(default_factory=dict)
    status_vec: Any = None
    status_clf: Any = None
    vocab: set = field(default_factory=set)
    pii_allowlist: set = field(default_factory=set)
    allowed_pairs: set = field(default_factory=set)

    def rule_config(self) -> dict[str, Any]:
        return {"allowed_pairs": self.allowed_pairs, "pii_allowlist": self.pii_allowlist}


def fit_reference(clean: pd.DataFrame, raw_sample: pd.DataFrame, raw_full_text: pd.Series | None = None) -> Reference:
    ref = Reference()
    for c in COLUMNS:
        ref.fingerprints[c] = set(clean[c].astype(str).value_counts().head(200).index)
        ref.value_types[c] = _kind(clean[c].iloc[0])
    ref.date_signatures = set(clean["created_date"].map(_signature).value_counts().index)
    ref.iso_forest = IsolationForest(n_estimators=100, contamination=0.001, random_state=RANDOM_SEED).fit(
        clean[["latitude", "longitude"]].to_numpy())
    for c, m, a in (("latitude", "lat_med", "lat_mad"), ("longitude", "lon_med", "lon_mad")):
        v = clean[c].astype(float)
        setattr(ref, m, float(v.median()))
        setattr(ref, a, float((v - v.median()).abs().median() * 1.4826))
    raw_null = raw_sample["resolution_description"].isna() | raw_sample["closed_date"].isna()
    ref.agency_null_rate = raw_null.groupby(raw_sample["agency"]).mean().to_dict()  # natural rates from RAW data
    ref.global_null_rate = float(raw_null.mean())
    dur = (pd.to_datetime(clean["closed_date"], format=DATE_FMT) - pd.to_datetime(clean["created_date"], format=DATE_FMT)).dt.total_seconds()
    ref.log_dur_q001 = float(np.quantile(np.log1p(dur.clip(lower=0)), 0.001))
    zb = pd.crosstab(clean["incident_zip"], clean["borough"])
    ref.p_boro_given_zip = (zb.div(zb.sum(axis=1), axis=0)).to_dict(orient="index")
    td = clean.groupby(["complaint_type", "descriptor"]).size()
    tot = td.groupby(level=0).sum()
    ref.p_desc_given_type = {t: (td[t] / tot[t]).to_dict() for t in tot.index}
    ref.allowed_pairs = {f"{t}||{d}" for (t, d), n in td.items() if n >= 2}
    # status classifier on RAW data (clean pool only has Closed rows)
    s = raw_sample.dropna(subset=["resolution_description", "status"])
    y = (~s["status"].isin(OPEN_STATUSES)).astype(int)  # 1 = closed
    ref.status_vec = TfidfVectorizer(ngram_range=(1, 2), min_df=3, max_features=50000)
    X = ref.status_vec.fit_transform(s["resolution_description"])
    ref.status_clf = LogisticRegression(max_iter=1000, class_weight="balanced").fit(X, y)
    ref.vocab = {t.lower() for txt in clean["resolution_description"].dropna().head(50000) for t in TOKEN_RE.findall(txt)}
    # PII allowlist: institutional numbers/emails = those repeated across >= 5 different requests
    text = raw_full_text if raw_full_text is not None else raw_sample["resolution_description"]
    text = text.dropna()
    for rx in (PHONE_RE, EMAIL_RE):
        freq = text.str.extract("(" + rx + ")")[0].dropna().value_counts()
        ref.pii_allowlist |= set(freq[freq >= 5].index)
    return ref


# ------------------------------------------------------------------ detectors
LOW_CARD = ("agency", "complaint_type", "descriptor", "incident_zip", "borough", "status")


def _overlap(vals: set, fp: set) -> float:
    return len(vals & fp) / max(1, min(len(vals), len(fp)))


def s_schema(batch, ref: Reference):
    """Value-profile matching: identify which reference column an unknown column holds (renames), and
    flag same-name categorical columns whose values no longer resemble the reference (content drift)."""
    d = Detection.empty(batch)
    missing = [c for c in ref.fingerprints if c not in batch.columns]
    extra = [c for c in batch.columns if c not in ref.fingerprints]
    for c in extra:
        vals = set(batch[c].astype(str).value_counts().head(200).index)
        cands = {m: _overlap(vals, ref.fingerprints[m]) for m in missing if m in LOW_CARD} or {"?": 0.0}
        best = max(cands, key=cands.get)
        d.alerts.append(f"schema drift: unknown column '{c}'" + (f" holds values of '{best}' (overlap {cands[best]:.0%})" if cands[best] > 0.3 else ""))
    if missing:
        d.alerts.append(f"schema drift: expected columns absent {missing}")
    for c in LOW_CARD:
        if c in batch.columns:
            ov = _overlap(set(batch[c].astype(str).value_counts().head(200).index), ref.fingerprints[c])
            if ov < 0.3:
                d.alerts.append(f"content drift: '{c}' values overlap reference only {ov:.0%}")
    d.batch = bool(d.alerts)
    return d


def _kind(v) -> str:
    if isinstance(v, (int, float, np.integer, np.floating)) and not isinstance(v, bool):
        return "number"
    return "text"


def s_types(batch, ref: Reference):
    """Share of values whose kind (number vs text) differs from the reference majority kind."""
    d = Detection.empty(batch)
    for c in batch.columns:
        if c in ref.value_types:
            share = batch[c].dropna().map(lambda v: _kind(v) != ref.value_types[c]).mean()
            if share > 0.5:
                d.batch = True
                d.alerts.append(f"type drift: {share:.0%} of '{c}' values are not {ref.value_types[c]}")
    return d


def s_date_format(batch, ref: Reference):
    d = Detection.empty(batch)
    sig = col(batch, "created_date").map(_signature)
    rare = ~sig.isin(ref.date_signatures)
    d.add_rows(rare, "created_date has a format signature never seen in the reference data")
    d.batch = bool(rare.mean() > 0.01)
    return d


def s_lat_lon(batch, ref: Reference):
    """Robust z-score (median / MAD) per coordinate vs reference; |z| > 8 is an outlier."""
    d = Detection.empty(batch)
    lat = pd.to_numeric(col(batch, "latitude"), errors="coerce")
    lon = pd.to_numeric(col(batch, "longitude"), errors="coerce")
    z = np.maximum(((lat - ref.lat_med) / ref.lat_mad).abs(), ((lon - ref.lon_med) / ref.lon_mad).abs())
    d.add_rows(z > 8, "coordinate robust z-score > 8 vs reference (median/MAD)")
    return d


def s_lat_lon_isolation_forest(batch, ref: Reference):
    """Kept for the record: IsolationForest trained on in-range NYC points did NOT flag swapped
    (far out-of-range) points - trees cannot isolate values beyond the training range any faster."""
    d = Detection.empty(batch)
    xy = pd.DataFrame({"lat": pd.to_numeric(col(batch, "latitude"), errors="coerce"),
                       "lon": pd.to_numeric(col(batch, "longitude"), errors="coerce")}).dropna()
    if len(xy):
        pred = pd.Series(ref.iso_forest.predict(xy.to_numpy()) == -1, index=xy.index)
        d.add_rows(pred, "coordinates are an IsolationForest outlier vs reference locations")
    return d


def s_exact_dup(batch, ref: Reference):
    d = Detection.empty(batch)
    h = pd.util.hash_pandas_object(batch.astype(str), index=False)
    d.add_rows(h.duplicated(keep="first"), "row hash seen earlier in the batch")
    return d


def _trigrams(s: str) -> set:
    s = re.sub(r"\s+", " ", s.lower())
    return {s[i:i + 3] for i in range(max(1, len(s) - 2))}


def s_near_dup(batch, ref: Reference):
    """Within blocks of (complaint_type, zip): pairs within 1 h whose text trigram-Jaccard >= 0.8."""
    d = Detection.empty(batch)
    if not has_columns(batch, "complaint_type", "incident_zip", "created_date"):
        return d
    t = pd.to_datetime(batch["created_date"], format=DATE_FMT, errors="coerce")
    text = (col(batch, "descriptor").astype(str) + " " + col(batch, "resolution_description").astype(str)).map(_trigrams)
    flags = pd.Series(False, index=batch.index)
    for _, idx in batch.groupby(["complaint_type", "incident_zip"]).groups.items():
        idx = sorted(idx, key=lambda i: (t[i] if pd.notna(t[i]) else pd.Timestamp.min))
        for a_i, a in enumerate(idx):
            for b in idx[a_i + 1:]:
                if pd.isna(t[a]) or pd.isna(t[b]) or (t[b] - t[a]).total_seconds() > 3600:
                    break
                inter = len(text[a] & text[b]) / max(1, len(text[a] | text[b]))
                if inter >= 0.8:
                    flags[b] = True
    d.add_rows(flags, "near-duplicate: same complaint+ZIP within 1 h and text similarity >= 0.8")
    return d


def s_null_spike(batch, ref: Reference):
    """Binomial z-test of each agency's null rate against its own historical rate."""
    d = Detection.empty(batch)
    if "agency" not in batch.columns:
        return d
    nullish = col(batch, "resolution_description").isna() | col(batch, "closed_date").isna()
    for agency, grp in nullish.groupby(batch["agency"]):
        n, k = len(grp), int(grp.sum())
        p = min(max(ref.agency_null_rate.get(agency, ref.global_null_rate), 0.005), 0.995)
        z = (k - n * p) / math.sqrt(n * p * (1 - p))
        if n >= 10 and z > 6:
            d.batch = True
            d.add_rows((batch["agency"] == agency) & nullish, f"agency {agency}: null rate {k / n:.0%} vs historical {p:.1%} (z={z:.1f} > 6)")
    return d


def s_closed_before_created(batch, ref: Reference):
    d = Detection.empty(batch)
    dur = (pd.to_datetime(col(batch, "closed_date"), format=DATE_FMT, errors="coerce")
           - pd.to_datetime(col(batch, "created_date"), format=DATE_FMT, errors="coerce")).dt.total_seconds()
    neg = dur < 0
    logd = np.log1p(dur.clip(lower=0))
    d.add_rows(neg | (logd < ref.log_dur_q001), f"resolution time below reference 0.1% quantile (log1p s < {ref.log_dur_q001:.2f})")
    return d


def s_zip_borough(batch, ref: Reference):
    d = Detection.empty(batch)
    p = [ref.p_boro_given_zip.get(z, {}).get(b, None) for z, b in zip(col(batch, "incident_zip"), col(batch, "borough"))]
    p = pd.Series(p, index=batch.index, dtype=float)
    d.add_rows(p.notna() & (p < 0.02), "P(borough | ZIP) < 2% in reference data")
    return d


def s_complaint_descriptor(batch, ref: Reference):
    d = Detection.empty(batch)
    p = [ref.p_desc_given_type.get(t, {}).get(x, 0.0) for t, x in zip(col(batch, "complaint_type"), col(batch, "descriptor"))]
    p = pd.Series(p, index=batch.index, dtype=float)
    known = col(batch, "complaint_type").isin(ref.p_desc_given_type)
    d.add_rows(known & (p < 0.001), "P(descriptor | complaint_type) < 0.1% in reference data")
    return d


def s_resolution_status(batch, ref: Reference):
    d = Detection.empty(batch)
    text = col(batch, "resolution_description").fillna("").astype(str)
    has = text.str.len() > 0
    if has.any():
        p_closed = pd.Series(ref.status_clf.predict_proba(ref.status_vec.transform(text[has]))[:, 1], index=text[has].index)
        is_closed = col(batch, "status").reindex(p_closed.index).eq("Closed")
        p_actual = np.where(is_closed, p_closed, 1 - p_closed)
        d.add_rows(pd.Series(p_actual < 0.05, index=p_closed.index),
                   "text classifier: P(actual status | resolution text) < 5%")
    return d


def s_pii(batch, ref: Reference):
    """Unusual tokens: unseen capitalised word pairs, unseen phone/email strings."""
    d = Detection.empty(batch)
    text = col(batch, "resolution_description").fillna("").astype(str)

    def score(t: str) -> bool:
        if any(m not in ref.pii_allowlist for m in re.findall(PHONE_RE, t) + re.findall(EMAIL_RE, t)):
            return True
        toks = TOKEN_RE.findall(t)
        for a, b in zip(toks, toks[1:]):
            if a[:1].isupper() and b[:1].isupper() and a.lower() not in ref.vocab and b.lower() not in ref.vocab:
                return True
        return False

    d.add_rows(text.map(score), "unseen phone/email or out-of-vocabulary capitalised name-like pair")
    return d


STATS: dict[str, Callable[[pd.DataFrame, Reference], Detection]] = {
    "renamed_or_dropped_column": s_schema, "type_change": s_types, "date_format_switch": s_date_format,
    "lat_lon_swap": s_lat_lon, "exact_duplicates": s_exact_dup, "near_duplicates": s_near_dup,
    "null_spike_agency": s_null_spike, "closed_before_created": s_closed_before_created,
    "zip_borough_mismatch": s_zip_borough, "complaint_descriptor_mismatch": s_complaint_descriptor,
    "resolution_status_contradiction": s_resolution_status, "pii_in_text": s_pii,
}
