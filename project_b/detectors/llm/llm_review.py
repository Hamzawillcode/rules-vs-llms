"""(c) LLM review — Gemini inspects a SAMPLE of rows plus the batch schema and names problems.

One call reviews one sample (default 30 rows) for all 12 problem types at once, because
every call spends scarce free-tier quota. Uses the model reserved for Project B.
"""
from __future__ import annotations

import json
from typing import Any

import pandas as pd

from project_b.corruption_injector.injector import PROBLEMS
from project_b.detectors.base import Detection
from shared.config import LLM_MODELS
from shared.gemini_client import GeminiClient

TAXONOMY = """Problem types (use exactly these ids):
renamed_or_dropped_column: a standard column is missing or has a non-standard name
type_change: numeric columns (unique_key, latitude, longitude) arrive as text
date_format_switch: created_date not in ISO format YYYY-MM-DDTHH:MM:SS.mmm
lat_lon_swap: latitude and longitude values exchanged (NYC is lat ~40.5-40.9, lon ~-74.3 to -73.7)
exact_duplicates: a row identical to another row
near_duplicates: same request repeated with slightly different time/text/key
null_spike_agency: one agency's rows suddenly missing resolution/closed_date/zip
closed_before_created: closed_date earlier than created_date
zip_borough_mismatch: incident_zip is in a different NYC borough than `borough`
complaint_descriptor_mismatch: descriptor does not belong to the complaint_type
resolution_status_contradiction: resolution text contradicts status (e.g. status Closed but text says still open)
pii_in_text: personal data (person's name, phone, email) in resolution_description (agency hotlines/emails are NOT personal)"""

SCHEMA = {
    "type": "object",
    "properties": {
        "batch_issues": {"type": "array", "items": {"type": "object", "properties": {
            "type": {"type": "string", "enum": PROBLEMS}, "explanation": {"type": "string"}}, "required": ["type", "explanation"]}},
        "row_issues": {"type": "array", "items": {"type": "object", "properties": {
            "row_id": {"type": "integer"}, "type": {"type": "string", "enum": PROBLEMS},
            "explanation": {"type": "string"}}, "required": ["row_id", "type", "explanation"]}},
    },
    "required": ["batch_issues", "row_issues"],
}

PROMPT = """You are a data-quality reviewer for NYC 311 service-request data feeding a CFO dashboard.
Review the batch schema and the sample rows. Report ONLY real problems; most rows are fine.
For each problem give the type id and a one-sentence explanation that cites the values.
{taxonomy}

BATCH SCHEMA (column: dtype): {schema}
SAMPLE ROWS (row_id = position in the batch):
{rows}"""


def render_rows(sample: pd.DataFrame, max_text: int = 160) -> str:
    lines = []
    for rid, row in sample.iterrows():
        rec = {k: (str(v)[:max_text] if isinstance(v, str) else (None if pd.isna(v) else v)) for k, v in row.items()}
        lines.append(json.dumps({"row_id": int(rid), **rec}, default=str))
    return "\n".join(lines)


class LLMReviewer:
    def __init__(self, client: GeminiClient | None = None, model: str | None = None):
        self.client = client or GeminiClient(model=model or LLM_MODELS["dq_review"], purpose="project_b")

    def review(self, batch: pd.DataFrame, sample_index: list[int], tag: str = "") -> tuple[dict[str, Detection], dict[str, Any]]:
        """Returns one Detection per problem type (flags only on sampled rows) + usage meta."""
        sample = batch.loc[sample_index]
        schema = {c: str(t) for c, t in batch.dtypes.items()}
        prompt = PROMPT.format(taxonomy=TAXONOMY, schema=json.dumps(schema), rows=render_rows(sample))
        # no thinking_budget: Gemini 3.x rejects thinking_budget=0 with 400 INVALID_ARGUMENT (cost 14 calls once)
        resp = self.client.generate_json(prompt, SCHEMA, temperature=0.0, cache_tag=tag)
        out = {p: Detection.empty(batch) for p in PROBLEMS}
        valid = set(sample_index)
        for it in resp.parsed.get("row_issues", []):
            if it.get("type") in out and it.get("row_id") in valid:
                m = pd.Series(batch.index == it["row_id"], index=batch.index)
                out[it["type"]].add_rows(m, f"LLM: {it.get('explanation', '')}")
        for it in resp.parsed.get("batch_issues", []):
            if it.get("type") in out:
                out[it["type"]].batch = True
                out[it["type"]].alerts.append(f"LLM (batch): {it.get('explanation', '')}")
        meta = {"rows_reviewed": len(sample_index), "latency_s": resp.latency_s, "input_tokens": resp.input_tokens,
                "output_tokens": resp.output_tokens, "thinking_tokens": resp.thinking_tokens,
                "ref_cost_usd": resp.reference_cost_usd(), "model": resp.model, "replayed": resp.replayed}
        return out, meta


CONFIRM_SCHEMA = {
    "type": "object",
    "properties": {"verdicts": {"type": "array", "items": {"type": "object", "properties": {
        "row_id": {"type": "integer"}, "contradiction": {"type": "boolean"}, "reason": {"type": "string"}},
        "required": ["row_id", "contradiction", "reason"]}}},
    "required": ["verdicts"],
}

CONFIRM_PROMPT = """For each NYC 311 record below, decide whether the resolution text CONTRADICTS the status.
Contradiction examples: status is Open / In Progress / Assigned but the text says the request was resolved, closed,
completed or that the agency took final action; OR status is Closed but the text says the request is still open,
pending, scheduled, assigned or in progress. Routine closure wording with status Closed is NOT a contradiction.
Return one verdict per row_id with a short reason quoting the words that decided it.

RECORDS:
{rows}"""


def confirm_status_contradictions(client: GeminiClient, batch: pd.DataFrame, rows: list[int], tag: str = "") -> tuple[pd.Series, list[str], dict[str, Any]]:
    """Targeted stage-3 check: send ONLY status + resolution text, ask a yes/no question per row."""
    recs = "\n".join(json.dumps({"row_id": int(i), "status": str(batch.at[i, "status"]),
                                 "resolution_description": str(batch.at[i, "resolution_description"])[:300]}) for i in rows)
    resp = client.generate_json(CONFIRM_PROMPT.format(rows=recs), CONFIRM_SCHEMA, temperature=0.0, cache_tag=tag)
    flags = pd.Series(False, index=batch.index)
    alerts = []
    for v in resp.parsed.get("verdicts", []):
        if v.get("row_id") in set(rows) and v.get("contradiction"):
            flags.at[v["row_id"]] = True
            if len(alerts) < 3:
                alerts.append(f"LLM: row {v['row_id']}: {v.get('reason', '')}")
    meta = {"rows_reviewed": len(rows), "latency_s": resp.latency_s, "input_tokens": resp.input_tokens,
            "output_tokens": resp.output_tokens, "thinking_tokens": resp.thinking_tokens,
            "ref_cost_usd": resp.reference_cost_usd(), "model": resp.model, "replayed": resp.replayed}
    return flags, alerts, meta
