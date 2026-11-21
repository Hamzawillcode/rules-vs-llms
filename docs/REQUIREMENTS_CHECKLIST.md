# Requirement checklist — Rules vs LLMs take-home

Source of truth: *Rules vs LLMs Take-Home Assignment for AI Eng.pdf* (5 pages).
Status: `[x]` done and tested · `[~]` partial · `[ ]` not started. Phase = where it is built.

## Ground rules (apply everywhere)
| # | Requirement | Phase | Status |
|---|---|---|---|
| G1 | Python 3.10+ | 1 | [x] (3.14 venv) |
| G2 | LLM = Gemini free tier | 1 | [x] live check READY (v1beta) |
| G3 | Official / named sources only (Income Tax Dept, Finance Acts 2024/2025, NYC Open Data) | all | [x] provisions digests cite the Acts; NYC Open Data only |
| G4 | **One command reproduces every reported number** | 7 | [~] `scripts/run_all.py` skeleton |
| G5 | Private GitHub repo shared with the hiring team | 7 | [~] private repo created; **add hiring team as collaborators** |
| G6 | Be able to explain/change every line (live in interview) | all | personal study notes (kept outside the repo) |
| G7 | Every choice backed by a measurement; measured vs estimated clearly labelled | 3,5–7 | [x] reports generated from results/*.json |

## Project A — Income-tax engine (FY 2024-25, salaried, old vs new regime)
Scope to cover: standard deduction · HRA exemption · 80C · 80CCD(1B) · 80D incl. senior-citizen parents · home-loan interest (self-occupied, s.24(b)) · s.87A rebate · surcharge **with marginal relief** · 4% cess. Exclude capital gains, business and other heads.

| # | Task | Phase | Status |
|---|---|---|---|
| A1a | ≥200 test cases with expected tax under **both** regimes | 3 | [x] 275 (FY24-25) + 270 (FY25-26), independent oracle |
| A1b | Edge cases around **every** threshold (slabs, 87A, surcharge tiers, marginal relief, deduction caps) | 3 | [x] -10/0/+10 at every threshold |
| A1c | ≥30 cases checked against the **official IT Dept calculator** (manual; record evidence) | 3 | [x] 29 cases / 58 figures checked on the e-filing portal: 39 exact, 9 rounding (s.288B), 10 explained (calculator omits marginal relief), 0 unexplained |
| A1d | 50 plain-language descriptions: varied styles, **Hinglish, incomplete, contradictory** | 3 | [x] nl_descriptions.json |
| A2a | Implementation 1: hand-coded rules (code/config) | 2 | [x] `tax_engine/` + `rules/fy2024_25.json`; 8/8 golden |
| A2b | Implementation 2: LLM at query time reads rule text and computes | 2 | [x] `llm_engine/`; live 7/8 golden (smoke) |
| A2c | Implementation 3: LLM compiles rule text → executable rules once; human-reviewed; runs without LLM | 2 | [x] `compiled_rules/`; raw 6/8 → reviewed 8/8; **user sign-off pending** |
| A3 | Free text → structured input; **ask a clarifying question instead of guessing** | 2 | [x] `parser/` (LLM extract + Python rules); 5 live smoke texts |
| A4 | Per implementation: rupee-exact accuracy · 10× repeat determinism · latency · cost / 1,000 requests · clause traceability of every rupee | 3 | [x] RESULTS_A.md §1 (LLM on budgeted sample) |
| A5 | Apply FY 2025-26 (Finance Act 2025) to all three; record time taken, what broke, **silent failures** | 3 | [x] RESULTS_A.md §4 |
| A6 | Final design ≤2 pages: 100k users, each component labelled rule/LLM/hybrid, justified by measurements, plan for next Budget | 7 | [x] RESULTS_A.md §5 |

## Project B — Data-quality layer (NYC 311, created in 2023)
| # | Task | Phase | Status |
|---|---|---|---|
| B0 | Download 2023 data (Socrata `erm2-nwe9`), verified, not truncated | 1 | [x] 3,224,723 rows verified |
| B1 | Profile raw data: real quality problems **with counts and examples** | 4 | [x] |
| B2 | Corruption injector, controlled rate, 12 types: (a) renamed/dropped column (b) type change (c) date-format switch mid-batch (d) lat/lon swap (e) exact dups (f) near-dups (g) null spike in one agency (h) closed < created (i) ZIP vs borough (j) complaint type vs descriptor (k) resolution vs status (l) PII in free text | 4 | [x] |
| B3 | For **every** problem type: (a) rules/schema (b) statistical/ML (c) LLM review (per row or batch sample) | 5 | [x] |
| B4 | Per type × detector: detection rate · false-alarm rate on clean batches · cost / million rows · laptop throughput · alert explainability | 5 | [x] |
| B5 | Hybrid pipeline (rules every row → stats per batch → LLM only on flagged/sampled); what it catches + end-to-end cost | 6 | [x] |
| B6 | Scale design ≤2 pages: 50M rows/day, 120 customers, different schemas; what changes and why | 7 | [x] |

## Deliverables
| File | Contents | Phase | Status |
|---|---|---|---|
| `project_a/` | 3 implementations, parser, test suite | 2–3 | [x] |
| `RESULTS_A.md` | comparison table, Task 5 change log, final design | 3, 7 | [x] |
| `project_b/` | injector, all detectors, hybrid pipeline | 4–6 | [x] |
| `RESULTS_B.md` | per-problem detection / false-alarm / cost table, real issues found, scale design | 5–7 | [x] |
| `DECISION_MATRIX.md` | one row per component/check: rule / statistical / LLM / hybrid + justifying measurement | 7 | [x] |
| `AI_USAGE.md` | tools used, for what, **one place the AI was wrong and how it was caught** | 7 | [x] |
| `README.md` | setup + one-command run | 1, 7 | [x] |

## Evaluation criteria (what the reviewers score)
A correctness · A handling change · B detection quality · B cost discipline · decision matrix · engineering quality (one command, clean structure, tests) · defence interview (50% weight).

## Known risks to manage
- **MEASURED (Phase 2): free-tier quota for gemini-2.5-flash on this key is 20 requests/DAY** (429 `GenerateRequestsPerDayPerProjectPerModel-FreeTier`, quotaValue 20). Phase 3 must budget calls (sample sizes, response caching/replay, other models' separate quotas, or spread across days) and report this constraint honestly.
- **Gemini free-tier quota** (requests/min and /day) limits LLM experiments → small, fixed evaluation subsets, client-side throttle, record token usage; report paid-tier-equivalent cost as an *estimate*.
- **Official calculator check (A1c)** is manual (web form) → budget ~45 min; record inputs/outputs in a CSV as evidence.
- Full 2023 dataset is ~3.2M rows → profiling on the full year; detector experiments on fixed-seed sampled batches.

## Findings carried forward
- **(Phase 1 → B1)** Source text contains double-encoded UTF-8 (mojibake): `’` stored as `â\x80\x99` in `resolution_description` — 111 of 6,187 non-null values on 2023-01-01 alone. Confirmed present in the source (we decode the CSV as UTF-8 explicitly), so it is a real quality problem to count in profiling.
