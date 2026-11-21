# RESULTS_B — Data-quality checks: rules, statistics or LLM review?

Generated from `results/project_b_metrics.json`, `project_b_hybrid.json` and `project_b_profile.json` by `python -m scripts.build_reports`.

## 1. Real issues in the 2023 data (Task B1)

Profiled all **3,224,723 rows** (verified complete against the server count) in 29.9 s.

| Issue found in the real 2023 data | Count | % of rows | Example / note |
|---|---|---|---|
| closed_before_created | 4,313 | 0.134% | closed_date earlier than created_date (negative resolution time) e.g. {"unique_key": "56426495", "created_date": "2023-01-03T09:34:00.000", "closed_date": "2022-12-30T09:34:00.000" |
| closed_equals_created | 62,611 | 1.942% | closed at the exact same second as created (often auto-closed / placeholder) e.g. {"unique_key": "56412696", "created_date": "2023-01-01T22:26:23.000", "closed_date": "2023-01-01T22:26:23.000" |
| closed_far_future | 1,708 | 0.053% | closed_date years in the future e.g. {"unique_key": "56416054", "created_date": "2023-01-01T14:26:00.000", "closed_date": "2026-07-16T10:00:00.000" |
| created_exactly_midnight | 2,439 | 0.076% | created at exactly 00:00:00 - likely date-only timestamps (time unknown) e.g. {"unique_key": "56416396", "created_date": "2023-01-01T00:00:00.000", "agency": "DOHMH", "complaint_type": "Fo |
| status_closed_no_closed_date | 20,251 | 0.628% | status Closed but no closed_date e.g. {"unique_key": "56686328", "status": "Closed", "closed_date": NaN, "agency": "DSNY"} |
| status_open_with_closed_date | 5,477 | 0.17% | open-type status but a closed_date is set e.g. {"unique_key": "56420192", "status": "Open", "closed_date": "2023-01-02T18:03:44.000", "agency": "DOB"} |
| missing_coordinates | 48,579 | 1.506% | latitude/longitude missing e.g. {"unique_key": "56408061", "incident_zip": NaN, "borough": "BROOKLYN", "agency": "DOT"} |
| coordinates_outside_nyc | 0 | 0.0% | coordinates outside the NYC bounding box |
| zip_bad_format | 3 | 0.0% | incident_zip not a 5-digit code e.g. {"unique_key": "56867722", "incident_zip": "N/A", "borough": "Unspecified"} |
| zip_outside_nyc | 240 | 0.007% | valid 5-digit ZIP but not an NYC ZIP range e.g. {"unique_key": "56460952", "incident_zip": "07740", "borough": "Unspecified"} |
| zip_borough_mismatch | 1,614 | 0.05% | ZIP prefix belongs to a different borough (prefix rule; some ZIPs legitimately straddle boroughs) e.g. {"unique_key": "56413505", "incident_zip": "10463", "borough": "MANHATTAN"} |
| borough_unspecified | 5,994 | 0.186% | borough Unspecified or missing e.g. {"unique_key": "56414169", "borough": "Unspecified", "incident_zip": NaN, "agency": "DOT"} |
| exact_duplicates_except_key | 20,227 | 0.627% | rows identical in every column except unique_key e.g. {"unique_key": "56411233", "created_date": "2023-01-01T00:18:00.000", "complaint_type": "Traffic Signal Condit |
| mojibake_text | 75,829 | 2.351% | double-encoded UTF-8 (e.g. a right quote stored as a-circumflex + control chars) e.g. {"unique_key": "56408061", "resolution_description": "Service Request status for this request is available on  |
| pii_phone_in_text | 108,680 | 3.37% | phone-number-like pattern inside resolution_description e.g. {"unique_key": "56412539", "resolution_description": "The Department of Buildings reviewed this complaint and  |
| pii_email_in_text | 4,621 | 0.143% | email address inside resolution_description e.g. {"unique_key": "56418215", "resolution_description": "The NYC Health Department has responded to your service  |
| pii_phone_frequency_analysis | 30 |  | phone-like matches are overwhelmingly a few institutional hotlines repeated thousands of times; 'count' = matches of numbers seen <5 times (the only candidates for personal data). A regex-only PII rule would raise every match as a false alarm. |
| pii_phone_in_descriptor | 0 | 0.0% | phone-like pattern in descriptor |
| complaint_type_case_variants | 13 |  | complaint_type values differing only by letter case e.g. ["APPLIANCE", "Appliance"] |
| open_status_but_resolution_says_closed | 1,325 | 0.041% | status is open-type but resolution text says the request was closed/resolved e.g. {"unique_key": "56427366", "status": "In Progress", "resolution_description": "NYC Parks will inspect the site |


The most useful finding: a regex for phone numbers matches 108,680 rows, but those are **53 distinct numbers, almost all agency hotlines** repeated thousands of times. A regex-only PII rule would flood the team with false alarms, so the PII check uses a frequency-derived allowlist (a statistic that becomes a rule).

## 2. Detection, false alarms, cost and throughput (Tasks B3/B4)

Setup: per problem type, 3 corrupted batches of 2,000 rows at 5% (schema problems corrupt the whole batch), plus 3 clean batches for the false-alarm rate. Reference profile fitted on 300,000 clean rows that never appear in test batches. LLM review is budget-limited: one 30-row sample per problem type (about a third corrupted rows when row-level) plus 2 clean samples. LLM detection is measured on the sampled rows. For row-level problems, detection is the share of corrupted rows flagged and the false-alarm rate is the share of clean rows flagged. For schema problems both are per batch.

| Problem | Rules: det / false alarm | Stats: det / false alarm | LLM: det / false alarm | Rules rows/s | Stats rows/s | Explainability |
|---|---|---|---|---|---|---|
| a) renamed_or_dropped_column | 100% / 0.00% | 100% / 0.00% | 100% / 0.00% | 54,319,317 | 1,375,030 | rule: exact / stat: score / LLM: prose |
| b) type_change | 100% / 0.00% | 100% / 0.00% | 0% / 0.00% | 51,742,594 | 473,511 | rule: exact / stat: score / LLM: prose |
| c) date_format_switch | 100% / 0.00% | 100% / 0.00% | error | 3,709,522 | 1,062,495 | rule: exact / stat: score / LLM: prose |
| d) lat_lon_swap | 100% / 0.00% | 100% / 0.00% | 100% / 0.00% | 5,531,971 | 8,878,196 | rule: exact / stat: score / LLM: prose |
| e) exact_duplicates | 100% / 0.00% | 100% / 0.00% | error | 679,119 | 565,451 | rule: exact / stat: score / LLM: prose |
| f) near_duplicates | 100% / 0.02% | 100% / 0.05% | 0% / 0.00% | 534,394 | 34,546 | rule: exact / stat: score / LLM: prose |
| g) null_spike_agency | 100% / 0.00% | 100% / 0.00% | error | 2,885,888 | 3,894,524 | rule: exact / stat: score / LLM: prose |
| h) closed_before_created | 100% / 0.00% | 100% / 0.07% | 100% / 0.00% | 3,639,488 | 2,529,777 | rule: exact / stat: score / LLM: prose |
| i) zip_borough_mismatch | 100% / 0.00% | 100% / 0.00% | 100% / 0.00% | 3,497,011 | 4,868,650 | rule: exact / stat: score / LLM: prose |
| j) complaint_descriptor_mismatch | 100% / 0.13% | 100% / 0.08% | 70% / 0.00% | 1,118,877 | 3,528,288 | rule: exact / stat: score / LLM: prose |
| k) resolution_status_contradiction | 62% / 2.57% | 48% / 0.17% | 100% / 0.00% | 195,152 | 92,120 | rule: exact / stat: score / LLM: prose |
| l) pii_in_text | 69% / 0.00% | 100% / 0.00% | 70% / 0.00% | 173,132 | 148,110 | rule: exact / stat: score / LLM: prose |


**Explainability**: rules state the exact violated condition ('closed_date earlier than created_date [100 rows, e.g. index ...]'). Statistics state a score and its threshold ('agency HPD: null rate 82% vs historical 6.1% (z=31 > 6)'). The LLM writes fluent prose that cites values, but it is unverifiable and differs between runs.

| Detector family | Cost per million rows | Throughput (laptop, 1 core) | Deterministic |
|---|---|---|---|
| Rules | $0 (compute only) | 173,132 - 54,319,317 rows/s per check | yes |
| Statistics / ML | $0 (compute only; fitting once takes seconds) | 34,546 - 8,878,196 rows/s per check | yes (seeded) |
| LLM review (every row) | $95 (reference estimate, 236 tokens/row) | 0.72 rows/s (gemma-4-31b-it) | not guaranteed |


Rejected alternative, measured: an **IsolationForest** on coordinates detected 0% of lat/lon swaps. A tree model trained on in-range NYC points cannot isolate far out-of-range points any faster. A robust z-score (median/MAD) detected 100%.

## 3. Hybrid pipeline, end to end (Task B5)

Stage 1: rules on every row (schema, types, date format, coordinates, exact and near duplicates, closed-before-created, ZIP-borough, PII phone/email with allowlist). Stage 2: statistics per batch (agency null spike against each agency's own baseline, P(descriptor | complaint), out-of-vocabulary names, a high-recall status-contradiction candidate net). Stage 3: the LLM only on stage-2 candidates for the semantic check. If the LLM is unavailable, candidates stay flagged as UNCONFIRMED (fail safe).

| Check (2,000-row mixed batch, 1% each) | Owner | v1_generic_review: det / false alarms | v2_targeted_confirmation: det / false alarms |
|---|---|---|---|
| lat_lon_swap | rule | 100% / 0 | 100% / 0 |
| closed_before_created | rule | 100% / 0 | 100% / 0 |
| zip_borough_mismatch | rule | 100% / 0 | 100% / 0 |
| complaint_descriptor_mismatch | stat | 100% / 1 | 100% / 1 |
| resolution_status_contradiction | stat->llm | 15% / 0 | 95% / 30 |
| pii_in_text | rule+stat | 100% / 0 | 100% / 0 |


Stage 2 alone (no LLM) on resolution vs status: detection 100%, 59 false alarms. **v1** asked a generic 12-type reviewer, which reported only the most glaring issue or two per call and rejected most true contradictions. **v2** asks one targeted yes/no question per candidate (status and resolution text only). v2 sent 39 of 2,000 rows (1.9%) to the LLM in 1 calls, 63.1 s and an estimated $0.0054.

On a clean 2,000-row batch with stage 3 off (worst case), checks raised: {'renamed_or_dropped_column': 0, 'type_change': 0, 'date_format_switch': 0, 'lat_lon_swap': 0, 'exact_duplicates': 0, 'near_duplicates': 0, 'closed_before_created': 0, 'zip_borough_mismatch': 0, 'null_spike_agency': 0, 'complaint_descriptor_mismatch': 2, 'pii_in_text': 0, 'resolution_status_contradiction': 47}.

## 4. Scale design — 50 million rows a day across 120 customers

**Projection from measured laptop numbers (estimates, labelled as such):**

| Quantity | Value | Basis |
|---|---|---|
| Rules + statistics throughput | 30,813 rows/s on 1 core | measured, hybrid stages 1-2 |
| CPU for 50M rows/day | 0.5 core-hours/day (about 0.5 cores if spread over an hour) | 50M / measured rate |
| Rows reaching the LLM | 1.9% = 975,000 rows/day | measured candidate share at 1% contamination |
| LLM tokens per candidate row | 119 | measured (targeted confirmation) |
| LLM cost, hybrid | about $60/day | estimate at gemini-2.5-flash list prices, 90/10 input/output |
| LLM cost if every row were reviewed | about $6,139/day, and at 0.72 rows/s it would need about 809 parallel calls all day | measured tokens/row and latency from the LLM review |
| Free tier | about 20 calls/model/day | measured: unusable at this scale. Paid tier with batching required |

**What changes at this scale**
1. **Schemas differ across 120 customers.** The rules become *per-tenant configuration* (column mapping, expected types, allowed values) generated once per customer. An LLM can *propose* column mappings at onboarding (an offline, reviewed, one-time task, like the compiled tax rules) but never runs per row.
2. **Statistics need per-tenant, per-segment baselines** (agency null rates, P(descriptor | complaint)) refreshed on a rolling window. Seasonality and new categories would otherwise raise false alarms, so thresholds are tuned per tenant against a false-alarm budget.
3. **The LLM stays a narrow confirmation step** on statistically flagged candidates, behind a daily cost cap per tenant, using batch APIs and caching of repeated texts (resolution texts are highly repetitive: one hotline number appears in 92k rows). When the cap is hit, alerts degrade to UNCONFIRMED instead of disappearing.
4. **Streaming architecture**: rules run inline at ingest (row-local, stateless). Statistics run per micro-batch (per tenant, per hour). Duplicate detection needs keyed state (a hash of key and time window), and near-duplicate detection needs blocking (complaint + ZIP + time bucket) to stay O(n).
5. **Alert routing**: a rule alert with an exact reason can block a dashboard refresh automatically. Statistical and LLM alerts go to review queues ranked by score, because a CFO-facing block needs an explainable cause.
6. **Rule-vs-LLM choices do not flip with scale. They harden.** Every type where rules or statistics measured near 100% detection with near-0 false alarms stays deterministic. Scale only multiplies the LLM's cost and latency penalty, so its share of rows must stay small.
