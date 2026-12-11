# RESULTS_B — Data-quality checks: rules, statistics or LLM review?

Generated from `results/project_b_metrics.json`, `project_b_hybrid.json` and `project_b_profile.json` by `python -m scripts.build_reports`.

## 1. Real issues in the 2023 data (Task B1)

Profiled all **3,224,723 rows** (verified complete against the server count) in 56.2 s. Verdicts: confirmed issue (the data contradicts itself), potential issue (suspicious, but the 12 downloaded columns cannot prove it), legitimate behaviour (looks wrong, but is explained), not found.

### 1a. The 12 problem types from the brief, in the real data

| Problem type (from the brief) | In the 2023 data? | Rows | % of rows | What it really is | Best check |
|---|---|---|---|---|---|
| a) Renamed or dropped column | no | 0 | 0.0% | All 365 daily files carry exactly the 12 expected columns. | Rule (schema) |
| b) Column type change | no | 3 | 0.0% | Every value parses as its column's type. The only exceptions are 3 ZIPs written as 'N/A', 'NA' and 'na', which are placeholders (see new issues), not a type change. | Rule (schema / parse) |
| c) Date format switch | no | 0 | 0.0% | One timestamp format throughout. What does vary is precision: some sources store dates only or whole minutes (see new issues). | Rule (format) |
| d) Latitude and longitude swapped | no | 0 | 0.0% | No swapped pairs and no coordinates outside the NYC bounding box; latitude and longitude are always missing together. | Rule (bounding box) |
| e) Exact duplicates | no | 0 | 0.0% | No row repeats in full and every unique_key is distinct. | Rule |
| f) Near-duplicates | yes: potential issue | 20,227 | 0.627% | Rows identical in all 11 other columns, down to the second. 91% are HPD and their keys were issued hours apart, so most look like separate requests the system created together, not double submissions. | Rule (candidates); needs more columns to confirm |
| g) Null spike in one agency | yes: confirmed issue | 29,131 | 0.903% | Three agencies spike. HPD's and DEP's missing resolution text is the November back-fill of flood-period requests, which arrived without it (a real defect). EDC's helicopter-noise requests are still In Progress for whole weeks, so their missing closing data is correct. | Statistics (per-agency weekly null rate) |
| h) Closed date earlier than created date | yes: confirmed issue | 4,313 | 0.134% | 4,313 rows, but only 39 have no explanation: 3,802 are one DOT workflow, 319 HPD rows of the November back-fill, the rest daylight saving or timestamp precision. | Rule, with the exceptions built in |
| i) ZIP code inconsistent with borough | yes: potential issue | 1,614 | 0.05% | The prefix rule flags 1,614 rows, but 1,596 are real geography (Marble Hill, Rikers Island). 18 border-ZIP rows remain. | Rule + reference table with exceptions |
| j) Complaint type inconsistent with descriptor | yes: potential issue | 172 | 0.005% | 82 combinations are very rare within a well-populated type (P < 0.1%, at most 5 rows). Most are real but rare sub-categories; a few look mis-filed. Deciding which needs meaning, not counts. | Statistics (candidates) + LLM (judgement) |
| k) Resolution description contradicting status | yes: confirmed issue | 8 | 0.0% | A keyword rule flags 1,777 open requests whose text says closed/resolved/completed; only 8 really say the request is closed. The rest are future tense, conditionals or 'the completed form'. | LLM on candidates (keyword rule is ~0.5% precise) |
| l) Personal data in free text | no | 0 | 0.0% | Phone patterns match 108,680 rows, but these are 53 numbers, all agency or referral hotlines repeated inside templates; e-mails are 3 government addresses; the name pattern's 4 hits are 'contact National Grid' and 'contact Con Ed'. No personal data. | Rule + frequency allow-list |


### 1b. Issues found that are not among the 12

| Issue found beyond the 12 | Rows | % of rows | Verdict | What it is | Best check | Example |
|---|---|---|---|---|---|---|
| Mojibake: UTF-8 text decoded as Latin-1 | 136,097 | 4.22% | Confirmed issue | 14 template texts, each repaired exactly by re-encoding as Latin-1 and decoding as UTF-8. | Rule (signature regex) + exact repair | `…nt of Transportation\xe2\x80\x99s website…` → “…nt of Transportation’s website…” |
| Placeholder strings instead of missing values | 72,565 | 2.25% | Confirmed issue | 'N/A' descriptors (NYPD, DHS), 'N/A' resolutions (DSNY) and dummy ZIPs such as '12345'. A null check sees none of them as missing. | Rule (placeholder list) | unique_key=56412518, agency=NYPD, descriptor=N/A, incident_zip=10456 |
| Status Closed but no closed_date | 20,251 | 0.628% | Confirmed issue | Almost all DHS 'Homeless Person Assistance': about half of that type's closed requests have no closing time. | Rule + per-agency rate | unique_key=57896350, agency=DHS, complaint_type=Homeless Person Assistance, status=Closed |
| November back-fill of flood-period requests | 17,060 | 0.529% | Confirmed issue | 17,060 requests, almost all created 28 Sep to 6 Oct 2023 (the flash flood and the week after), were keyed 13 to 16 Nov 2023, about six weeks late: 13,612 HPD, 3,195 DEP, 253 DOB. None of them has resolution text, and HPD's arrived in Title Case (every other HPD row is UPPER CASE) with closing dates without a time. | Statistics (unique_key as a clock) + format mix per agency | unique_key=59435179, agency=HPD, created_date=2023-09-28T23:01:07.000, complaint_type=Plumbing, descriptor=Water Supply, closed_date=2023-10-06T00:00:00.000 |
| Test records in production data | 2 | 0.0% | Confirmed issue | DEP '311 Integration Test' records. | Rule | unique_key=56588939, agency=DEP, complaint_type=ZTESTINT, resolution_description=The Department of Environmental Protecti |
| Date-only timestamps (time stored as 00:00:00) | 102,419 | 3.176% | Potential issue | The date is right but the time of day is unknown, so durations and hour-of-day analysis are off by up to a day. | Statistics (share of midnight values per agency) | unique_key=56412539, agency=DOB, created_date=2023-01-01T13:09:51.000, closed_date=2023-01-11T00:00:00.000 |
| Closed in the same second as created | 62,611 | 1.942% | Potential issue | Concentrated in inspection-type complaints (DOHMH rodents, DOT street lights) whose texts state an outcome: likely records entered after the work, so their durations are meaningless. | Rule + per-agency share | unique_key=56412696, agency=DOHMH, complaint_type=Rodent, created_date=2023-01-01T22:26:23.000 |
| Missing coordinates | 48,579 | 1.506% | Potential issue | Structural for Highway Condition (no single address); a geocoding gap for Street Condition and others. | Rule + per-type baseline | unique_key=56408061, agency=DOT, complaint_type=Traffic Signal Condition |
| Default or masked coordinates (Queens 'Drug Activity') | 13,973 | 0.433% | Potential issue | Most Drug Activity complaints sit on a few exact points, almost all in Queens, while elsewhere they are spread normally: the location looks replaced by a fixed point. | Statistics (exact-point frequency) | unique_key=56414071, complaint_type=Drug Activity, borough=QUEENS, latitude=40.73009934988612, longitude=-73.81090754397326 |
| Borough 'Unspecified' | 5,994 | 0.186% | Potential issue | A placeholder; part of these rows still have coordinates, so the borough could be recovered. | Rule | unique_key=56414169, agency=DOT, complaint_type=Ferry Complaint, incident_zip=nan |
| Open status but a closed_date is set (outside the street-light workflow) | 1,691 | 0.052% | Potential issue | Every open DOB request has a closed_date, usually its creation day: 311 closes its own ticket when it hands the case to DOB, while status follows DOB. | Rule + documentation | unique_key=56420192, agency=DOB, status=Open, closed_date=2023-01-02T18:03:44.000 |
| Status 'Unspecified' | 1,414 | 0.044% | Potential issue | Mostly DSNY; nearly all have a closed_date and a text describing finished work. | Rule (+ the text tells the real status) | unique_key=56421800, agency=DSNY, closed_date=2023-01-12T14:34:53.000, resolution_description=The Department of Sanitation investigate |
| Other rows entered more than 30 days after created_date | 263 | 0.008% | Potential issue | Outside the back-fill, 263 rows were keyed more than 30 days after their created_date, mostly DOT and OTI, some a year late. created_date records when the problem was reported, not when the record arrived. | Statistics (unique_key as a clock) | unique_key=61759317, agency=DOT, complaint_type=Street Condition, created_date=2023-06-02T23:41:51.000 |
| Minute-precision timestamps | 307,382 | 9.532% | Legitimate behaviour | Some sources record time to the minute (1.7% of times would end in :00 by chance). Not an error, but duplicate and duration checks must allow for it. | Statistics (share of :00 seconds per agency) | unique_key=56408061, agency=DOT, created_date=2023-01-01T00:32:00.000 |
| Daily volume spike | 31,365 | 0.973% | Legitimate behaviour | 29 Sep 2023, New York's flash flood, and the Monday after it. 5,930 of the 17,962 requests on 29 Sep arrived in the November back-fill; without them it is still the busiest day of the year, but its robust z drops from 8.4 to 3.0. | Statistics (robust z-score of daily volume) |  |
| Bulk administrative closure | 3,600 | 0.112% | Legitimate behaviour | Thousands of requests created across the year, closed within two seconds by a batch job. Their durations measure the batch, not the work. | Statistics (rows per closing second) | unique_key=56421749, agency=DSNY, complaint_type=Graffiti, created_date=2023-01-02T07:06:22.000, closed_date=2023-12-20T11:07:09.000 |


**What the profile says about rules vs LLMs.** 6 of the 12 problem types (a, b, c, d, e, l) never occur in the 2023 data, which is why detection is measured on injected corruption (section 2). Where a type does occur, the raw rule count overstates it: closed-before-created flags 4,313 rows but only 39 have no explanation (one DOT workflow, the November back-fill, daylight saving and timestamp precision explain the rest); the ZIP-prefix rule flags 1,614 rows, 1,596 of them real geography (Marble Hill, Rikers Island); a keyword rule for status vs resolution text flags 1,777 rows, of which 8 are real contradictions (0.5% precision). That last check needs meaning, not keywords, so it is the one place an LLM earns its cost; because the text is templated (794 distinct texts), each template needs judging only once.

The PII check shows the same pattern: a phone regex matches 108,680 rows, but those are **53 distinct numbers, all agency or referral hotlines** repeated inside templates. A regex-only PII rule would flood the team with false alarms, so the PII check uses a frequency-derived allow-list (a statistic that becomes a rule).

The largest single defect is not among the 12: **17,060 flood-period requests were keyed about six weeks late in one November back-fill** (13,612 HPD, 3,195 DEP, 253 DOB). It surfaces in four separate checks (HPD's change of spelling, the HPD and DEP null spikes, closed-before-created, the 29 Sep volume spike), and only `unique_key` read as a clock ties them together. No rule or LLM looking at one row at a time can see it: it takes statistics across rows.

The evidence behind every verdict (examples, breakdowns, charts) is in `project_b/profiling/eda.ipynb`, which imports the same checks from `project_b/profiling/profile.py`.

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
