# AI usage

## Tools and what they were used for
| Tool | Used for |
|---|---|
| Claude Code (Claude Opus) | Coding assistant working to my plan: wrote most of the code, tests and report generators, and produced study notes for me (not part of the submission). Every file was run and tested locally. Numbers come only from executed scripts. |
| Gemini (free tier), the **system under test** | `gemini-2.5-flash` (Phase 2: LLM engine smoke run, FY 2024-25 rule compilation), `gemini-3-flash-preview` (LLM at query time), `gemini-3.1-flash-lite` (parser, FY 2025-26 compilation), `gemini-3.5-flash-lite` and `gemma-4-31b-it` (Project B LLM review, reserved budget). |

## How the work was split
**What I did**
- **Planned the work.** I wrote the plan the AI followed: the seven phases, repository layout, technology stack and working rules (no frontend, fixed seeds, never fabricate results, label estimates, test everything). I also required a revision document per phase, so I would understand every component.
- **Set up the environment and the Gemini access** (Python virtual environment, API key).
- **Made the key decisions** at each turn. I stayed on the Gemini free tier as the brief requires. When the quota turned out to be 20 requests/day, I chose to **reserve LLM quota for Project B**. I prioritised a complete, reproducible submission over extras before the deadline, and kept personal notes out of the submission.
- **Checked the tax engine against the official calculator by hand.** I entered 29 cases (58 tax figures) into the Income Tax Department's e-filing calculator, re-checked the two cases I had mistyped, and confirmed the explanations for every difference.
- **Reviewed the results** and the reasoning behind each choice before submitting.

**What the AI did**
- Wrote most of the code, the tests and the report generators, ran the experiments, and drafted the result documents from the measured data.
- It also made mistakes, listed below. Most were caught by tests, by live runs, or by my questions during review.

## The one place the AI was wrong that matters most
**Gemini compiled the tax law into code that looked right and was silently wrong, twice.**
FY 2024-25 (`gemini-2.5-flash`): surcharge marginal relief used `>=` instead of `>` at each threshold, overstating tax by about Rs 1.1-1.3 lakh above Rs 50 lakh and Rs 1 crore.
FY 2025-26 (`gemini-3.1-flash-lite`): surcharge was hard-coded to 0, and the "round to ten" helper rounded to the rupee.
Both passed the static safety check. **How it was caught:** validation against hand-worked golden cases refused approval (6/8 and 4/6),
and a differential test against the hand-coded engine measured the damage (raw FY 2025-26 module: 164/270 wrong total tax).
The fixes were made in `*_reviewed.py` copies (diffs kept), then re-validated (270/270) and pinned by SHA-256.
The query-time LLM (`gemini-2.5-flash`) made the same surcharge error with internally consistent arithmetic, so nothing flagged it.

The coding assistant was also wrong. Those incidents are logged below with how each was caught.

## Incident log: where AI output was wrong or risky, and how it was caught
| Phase | What happened | How it was caught | Fix |
|---|---|---|---|
| 1 | The first downloader design was a single offset-paginated query over the whole year. Probing the live API showed one ordered *month* query takes ~27s and a year-wide query timed out at 60s, so that design would have been slow and fragile. | Measured the API with curl before writing code. | Switched to day partitions, each verified against a server-side grouped `count(*)`. |
| 2 | While hand-working golden case G4 (new regime, taxable Rs 9,25,000), the AI first wrote the slab tax as Rs 22,500, dropping the Rs 20,000 from the 3-7L slab. The correct value is Rs 42,500. | Re-derived each slab line by line while writing the expected values. | Corrected before any test used it. Expected values are written with explicit working so a reviewer can re-check them. |
| 2 | The Phase 1 Gemini client created `genai.Client(api_key=...)` and assumed the SDK's default API version supported JSON mode. In google-genai 3.6 the default is `v1`, which rejects response schemas with `400 INVALID_ARGUMENT: JSON mode is not enabled for api version v1`. The offline tests passed because they use a fake SDK client. | The live readiness check (`scripts/check_gemini.py`) failed on its first real run. | Client now pins `api_version="v1beta"` (overridable with `GEMINI_API_VERSION`). Lesson: fakes test our logic, not the provider's contract. Keep one live smoke test. |
| 2 | Gemini 2.5 Flash compiled the FY 2024-25 provisions into a 396-line rule module that passed the static safety check and 6/8 golden cases. It applied surcharge marginal relief with the wrong boundary: at the threshold it used that band's rate (`>=`) instead of the previous band's (`>`), so relief never applied above Rs 50 lakh or Rs 1 crore. The tax was overstated by about Rs 1.1-1.3 lakh, with no error raised (a silent failure). | Validation against hand-worked golden cases G5/G8 (`review validate`) refused approval. | Fixed in a `_reviewed.py` copy (four comparisons; the raw file is kept for audit). Then 8/8 golden cases and 0/6000 total-tax disagreements in a differential test. |
| 2 | The AI added an offline `run_all` step (`smoke_golden --only rules compiled_rules`) that wrote to the same results file as the live LLM run, overwriting the per-case LLM data. Free-tier quota was already used for the day, so it could not be regenerated immediately. | Noticed the `implementations` list in the results file no longer contained `llm_query_time`. | `smoke_golden` now merges results per implementation. The lost run's figures are kept as a clearly labelled console transcription (`results/phase2_llm_smoke_console_record.md`) until it is re-run. |
| 3 | The Gemini client from Phase 1 never set a request timeout, and the google-genai SDK's default waits indefinitely. One compile request hung for 27 minutes at 0% CPU while the 6-hour deadline was running. | The process showed 0% CPU and no output, checked with `ps`. | Added `timeout_s` (default 240 s, `GEMINI_TIMEOUT_S`). A timed-out request is classified as a network error and retried. |
| 5 | The AI's LLM reviewer passed `thinking_budget=0`, which Gemini 3.x models reject with `400 INVALID_ARGUMENT`. The evaluation loop had no fail-fast, so it sent 14 identical failing requests and used 14 of the 18-call budget for `gemini-3.5-flash-lite`. The per-model budget cap stopped it from using up the model's quota completely. | The evaluation output showed 14 failures with the same 400 error, and the usage ledger showed 14 calls spent. | Removed the parameter. The harness now aborts on the first non-retryable error. The evaluation moved to Project B's reserved backup model (`gemma-4-31b-it`). Lesson: test one live call before any loop. |
| 6 | The AI's first Project B statistical detectors raised false alarms on every clean batch: the schema fingerprint matcher mis-paired high-cardinality columns, and the type check compared numpy `int64` with Python `int`. Its first coordinate model (IsolationForest) detected 0% of lat/lon swaps. | The first evaluation run showed false-alarm rate 1.0 on clean batches and detection 0.00 for swaps. | Matching restricted to categorical columns, value kinds compared, and a robust z-score used for coordinates. The IsolationForest result is kept as a measured, rejected alternative. |
| 6 | The AI's first hybrid design asked the generic 12-type LLM reviewer to confirm candidates. It rejected most true contradictions (detection 15%). | End-to-end hybrid measurement. | Added a targeted yes/no confirmation prompt (v2). Both versions are reported. |
| 6 | The AI's fail-fast logic treated "gave up after 503 retries" the same as a 4xx bug, and aborted the whole LLM evaluation after one overloaded call. | The evaluation log showed an abort after 2 of 12 types. | Abort only on non-retryable errors. Overloads skip the one type and are reported as errors. |
