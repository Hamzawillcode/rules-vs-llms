# Rules vs LLMs — take-home (Fire AI)

Two systems, each built three ways and measured, to decide where a deterministic rule is the right tool,
where an LLM pays for itself, and where a hybrid works best.

| Deliverable | Where |
|---|---|
| Project A code (3 tax engines, parser, test suite) | [`project_a/`](project_a/) |
| Project A results, Task 5 change log, final design | [`RESULTS_A.md`](RESULTS_A.md) |
| Project B code (profiler, injector, 3 detector families, hybrid) | [`project_b/`](project_b/) |
| Project B results, real issues, scale design | [`RESULTS_B.md`](RESULTS_B.md) |
| Project B data profile with evidence (EDA notebook) | [`project_b/profiling/eda.ipynb`](project_b/profiling/eda.ipynb) |
| Decision matrix | [`DECISION_MATRIX.md`](DECISION_MATRIX.md) |
| AI usage note (tools, and where the AI was wrong) | [`AI_USAGE.md`](AI_USAGE.md) |
| Requirement checklist | [`docs/REQUIREMENTS_CHECKLIST.md`](docs/REQUIREMENTS_CHECKLIST.md) |

## One command reproduces every number

```bash
python3 -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt
python -m scripts.download_nyc311          # one-off: verified 2023 snapshot, 3,224,723 rows (~7 min)
python -m scripts.run_all                  # reproduces every reported number
```

`run_all` runs in **replay mode** by default. Every Gemini response used in the results is recorded in
[`results/llm_cache/`](results/llm_cache/), so the full pipeline (tests, both projects' measurements and the
generated `RESULTS_*.md` / `DECISION_MATRIX.md`) reproduces with **no API key and no quota**.
`python -m scripts.run_all --live` calls Gemini for anything not cached, within hard per-model daily caps.

To make live calls: `cp .env.example .env` and set `GEMINI_API_KEY`. `.env` is git-ignored.

## How the work is organised

```
project_a/
  models.py                 common interface: TaxInput -> ComparisonResult (all 3 implementations)
  tax_engine/               A. hand-coded rules: engine.py (logic) + rules/fy*.json (data, clause per value)
  llm_engine/               B. LLM at query time (Gemini reads provisions text per request)
  compiled_rules/           C. LLM compiles rules once -> static check -> golden validation -> SHA-256 approval -> runtime (no LLM)
  parser/                   plain language -> TaxInput or clarifying question (LLM extracts, Python verifies)
  testsuite/                independent oracle, 200+ case generator, official-calculator sheet
  data/                     provisions text, golden cases, test suites, 50 descriptions
  evaluate.py, compare.py   Task A4 measurements; side-by-side comparison
project_b/
  profiling/profile.py      Task B1 profile of the full 2023 data: the 12 problem types + issues found beyond them
  profiling/eda.ipynb       the same checks with the evidence (examples, breakdowns, charts); run_all re-executes it
  corruption_injector/      Task B2, 12 problem types with ground-truth labels
  detectors/{rules,statistical,llm}/   Task B3, one detector per type per family
  hybrid/pipeline.py        Task B5, rules -> stats -> LLM on candidates only (fails safe)
  evaluate.py               Task B4 measurements
shared/                     config, Gemini client (retry, timeout, throttle, cache, budget), metrics
scripts/                    download_nyc311, run_all, run_notebook, build_reports, check_gemini
results/                    every measured number (*.json), LLM cache, usage ledger
```

## Useful commands

```bash
python -m project_a.compare --case G5_surcharge_marginal_relief_50L --only rules compiled_rules
python -m project_a.compare --text "Salary 18 lakh per year, age 30, PPF 1.5L, no rent"
python -m project_a.compiled_rules.review validate <generated_file.py> --fy 2025-26
python -m project_a.testsuite.official_check compare     # after filling the official-calculator sheet
python -m project_b.hybrid.pipeline
python -m pytest -m "not network"                        # offline test suite
```

## Gemini free-tier constraints (measured, and how they shaped the work)

* `gemini-2.5-flash` on this key allowed **20 requests/day**; it was exhausted in Phase 2. The work then used
  `gemini-3-flash-preview` (LLM tax engine), `gemini-3.1-flash-lite` (parser, FY 2025-26 compile) and
  `gemini-3.5-flash-lite` / `gemma-4-31b-it` (**reserved for Project B** by a hard budget in `shared/config.py`).
* Every live call is counted in [`results/llm_usage_ledger.json`](results/llm_usage_ledger.json).
* LLM measurements therefore use **samples**, stated with their size in the results. Rule-based measurements use every case.
* Costs for preview models are **reference estimates** (measured tokens × `gemini-2.5-flash` list price), labelled as such.

## Status and honest gaps

* Official-calculator check (Task A1, >=30 cases): `project_a/data/official_calculator_checks.csv` lists 32 cases with our totals.
  The official calculator is an interactive web form, so this check is done by hand. Its status is printed in `RESULTS_A.md`.
* LLM-compiled rules were reviewed with AI assistance (see the `REVIEW FIX` comments and `approved.json`). Human sign-off is pending.
* Some LLM calls failed under provider load (503/504). They are counted as errors in the results, not retried until they succeed.
