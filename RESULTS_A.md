# RESULTS_A — Income-tax engine: rules, LLM or both?

All figures below are generated from `results/project_a_metrics.json` by `python -m scripts.build_reports`. LLM figures come from recorded responses (`results/llm_cache/`), so `LLM_MODE=replay` reproduces them with no API calls.

## 1. Comparison table (Task A4)

| Metric | A. Hand-coded rules | B. LLM at query time | C. LLM-compiled rules (reviewed) |
|---|---|---|---|
| Rupee-exact total tax, FY 2024-25 | 275/275 | 5/5 (FY24-25 sample) | 275/275 |
| Rupee-exact total tax, FY 2025-26 | 270/270 | 2/2 (FY25-26 sample) | 270/270 |
| Every breakdown field exact | 275/275, 270/270 | see per-case JSON | 179/275, 156/270 (+-Rs 1 rounding of intermediates) |
| Deterministic over 10 repeats | 20/20 inputs | 7/10 runs completed, 1 distinct output(s) among them (7 correct); 3 runs failed (daily quota) | 20/20 inputs |
| Latency per request (both regimes) | 44 us | p50 185.3 s, p95 197.5 s | 31 us |
| LLM calls per request | 0 | 1 | 0 (1 call once per Budget, at compile time) |
| Cost per 1,000 requests | $0 (compute only) | $97.85 (ref.) | $0 at runtime |
| Every rupee traces to a clause | 100% of non-zero amounts (engine-attached clause) | model-written 'workings', unverified | 100% (reviewer-checked clause dict) |
| Sample size | 275 + 270 cases | 14 calls (gemini-3-flash-preview) | 275 + 270 cases |


*Cost* for B is a **reference estimate**: measured tokens priced at gemini-2.5-flash list prices ($0.3/1M input, $2.5/1M output incl. thinking) because the preview model used has no published price; on the free tier the cash cost is $0 but the quota is the binding constraint (see §5). LLM calls that failed (503/504/timeouts after retries) are counted as errors: 3.

### Why B was only measured on a sample

The free tier allows about 20 requests per model per day (measured: `gemini-2.5-flash` = 20, then 429 `GenerateRequestsPerDayPerProjectPerModel-FreeTier`). B was therefore run on the hand-worked cases most likely to expose errors (87A marginal relief, surcharge marginal relief, all deductions, super senior), plus 10 repeats of one input. A and C were run on every case.

**Model matters.** In Phase 2, `gemini-2.5-flash` scored 7/8 on the golden cases. It missed surcharge marginal relief at Rs 50 lakh (tax overstated by Rs 1.17 lakh) and raised **no** internal-consistency flag, so the error was silent. `gemini-3-flash-preview` (thinking model) got every sampled case right, including that one, but needed ~37,669 thinking tokens and a median 185 s per request. Correct on a small sample is not the same as verified: nothing in the answer shows *which* cases it would get wrong.

## 2. Test suite (Task A1)

* **275 FY 2024-25 cases and 270 FY 2025-26 cases** (`project_a/data/test_cases_fy*.json`), each with expected tax under both regimes.
* Expected values come from an **independent oracle** (`project_a/testsuite/oracle.py`): a second implementation with no shared code, exact `Fraction` arithmetic and inline constants. It agrees with all 8 + 6 hand-worked cases (`golden_cases*.json`, working shown). Engine and oracle agree on every field of every case.
* Edge cases around **every** threshold, at -10 / at / +10 rupees: new and old slab limits (by age), 87A limits and the marginal-relief zone, surcharge thresholds at 50 lakh, 1 crore, 2 crore and 5 crore with marginal relief, each HRA limb binding (metro and non-metro), 80C / 80CCD(1B) / 80D caps (self and parents, senior and non-senior), the home-loan cap, deductions exceeding gross total income, standard deduction above salary, and 288A/288B rounding. 100 seeded random profiles are added on top.

| Category (FY 2024-25) | Rules: total tax exact |
|---|---|
| hand-worked golden | 8/8 |
| new slab boundary | 15/15 |
| old slab boundary | 36/36 |
| 87A new regime | 11/11 |
| 87A old regime | 6/6 |
| surcharge / marginal relief | 56/56 |
| HRA | 10/10 |
| 80C cap | 4/4 |
| 80CCD(1B) cap | 3/3 |
| 80D self | 8/8 |
| 80D parents | 5/5 |
| home-loan interest | 3/3 |
| VI-A capped at GTI | 2/2 |
| standard deduction cap | 4/4 |
| rounding 288A/288B | 4/4 |
| random profile | 100/100 |


* **Official calculator: 29 cases, 58 tax figures** checked by hand on the Income Tax Department's e-filing portal (official e-filing portal Basic Calculator (Income Tax Act 1961); our taxable income entered, so the check covers slabs, 87A, surcharge, marginal relief, cess and rounding (not the deduction step)). Results (`results/official_calculator_check.json`, `python -m project_a.testsuite.official_check compare`):
| Outcome | Figures | Meaning |
|---|---|---|
| Exact match | 39 | same tax to the rupee |
| Rounding only (Rs 1-5) | 6 | the calculator shows exact rupees; the engine rounds to Rs 10 as s.288B requires |
| Explained by the calculator omitting marginal relief | 10 | reproduced to the rupee by a model of the calculator with no 87A marginal relief and surcharge relief only at Rs 50 lakh. The Act provides both reliefs, so the engine keeps them |
| Unexplained | 3 | inconsistent with any rate model, so probably manual-entry slips. Listed for re-check |

Apart from the unexplained figures, every figure is either an exact match or differs for a stated, reproducible reason. The official Basic Calculator simplifies the law in three places (87A marginal relief, surcharge marginal relief above Rs 50 lakh, s.288B rounding). That is why a calculator cannot replace the hand-worked golden cases as the reference.

* **50 plain-language descriptions** (`project_a/data/nl_descriptions.json`): English, formal, informal, Hinglish, incomplete, contradictory and tricky (crore, lakh, typos, take-home vs gross).

## 3. Plain-language input (Task A3)

Hybrid design: the LLM (`gemini-3.1-flash-lite`) only **extracts facts with verbatim evidence quotes**. Python verifies each quote is in the text and that the number appears in its quote, converts monthly to annual, sums listed items, detects contradictions, maps city to metro and age to category, and asks a **clarifying question** whenever something needed is missing or conflicting.

|  | v1 (first run) | v2 (after error analysis) |
|---|---|---|
| Correct outcome (status + exact fields, or right question) | 46/50 | 48/50 |
| Guessed when it should have asked (unsafe) | 0 | 0 |
| Asked when the description was complete (safe, annoying) | 3 | 1 |
| By style | english 9/10, formal 2/2, informal 2/3, hinglish 8/10, incomplete 10/10, contradictory 8/8, tricky 7/7 | english 9/10, formal 2/2, informal 3/3, hinglish 9/10, incomplete 10/10, contradictory 8/8, tricky 7/7 |


v2 adds one deterministic rule (an explicitly negated mention such as 'no rent' or 'kiraya nahi deta' means Rs 0). It was re-scored from the **same cached LLM extractions**, so it costs no LLM calls. It was tuned on the same 50 descriptions, so v2 is optimistic. The remaining failures are safe: the parser asked when it could have answered. Extraction runs 10 descriptions per call to save quota. Single-description calls took 1.4 s, 11.3 s, 1.4 s.

## 4. Task 5 — the law changes (FY 2025-26, Finance Act 2025)

Change applied: new-regime slabs 0-4L nil / 4-8L 5% / 8-12L 10% / 12-16L 15% / 16-20L 20% / 20-24L 25% / above 24L 30%; section 87A in the new regime raised to income up to Rs 12 lakh, rebate up to Rs 60,000, marginal relief kept. Old regime, deductions, surcharge and cess are unchanged.

|  | A. Rules | B. LLM at query time | C. LLM-compiled rules |
|---|---|---|---|
| What had to change | New data file `rules/fy2025_26.json` (slabs, 87A). 0 lines of code. | New provisions text `data/provisions/fy2025_26.md`. 0 code. | New provisions text, then regenerate the module with an LLM, review it, fix it, re-approve it |
| Effort (agent wall-clock, measured) | ~1 min edit + 270-case verification | ~2 min text edit | 3 failed compile attempts (503/504, one 27-min hang that exposed a missing timeout), 1 success (30 s), ~10 min review |
| What broke | Nothing. All 270 FY 2025-26 cases exact on first run | Nothing structurally. Correctness is only as good as the model on each request; FY25-26 sample 2/2 | Raw module (gemini-3.1-flash-lite): surcharge hard-coded to 0; 288A/288B rounding to the rupee instead of to ten; floats; no clauses |
| Silent failures (wrong answer, no error) | 207/270 new-regime answers wrong if last year's engine is reused. Asking for FY 2025-26 without a rule file fails loudly (FileNotFoundError) | Would compute last year's law if given last year's text. Errors are self-consistent (G5 in Phase 2) | Raw module: 164/270 total tax wrong (106/270 right) and passed the static check. Golden validation (4/6) blocked approval. The runtime refuses unapproved or modified files |
| After the fix | 270/270 | sample above | 270/270 after review |


For comparison, the FY 2024-25 compile (`gemini-2.5-flash`, 396 lines, 97 s) had one boundary bug repeated four times (`>=` instead of `>` in surcharge marginal relief). Raw: 6/8 golden cases, and 327 of 6,000 differential calculations disagreed on total tax. Reviewed: 0.

## 5. Final design — what I would ship to 100,000 users

```
 user text ──► [PARSER: hybrid] ──► questions? ──► user
                 LLM extracts facts + quotes
                 Python verifies / annualises / asks
                       │ complete TaxInput
                       ▼
               [TAX ENGINE: rule]  ◄── rules/fy2025_26.json (data, clause per value, version-controlled)
                 Decimal, statutory order, Step+clause per amount
                       │
                       ▼
               [EXPLANATION: rule] (rendered from the same Steps)  ──►  answer + "why", every rupee cited
   offline, once per Budget:
   [RULE AUTHORING: hybrid]  LLM drafts JSON/code from the Finance Act ─► golden + oracle + differential tests ─► human approval (SHA-256)
```

| Component | Label | Why (measurement) |
|---|---|---|
| Tax computation | **Rule** | 100% rupee-exact on 545 cases, deterministic, ~40 µs, $0. The LLM at query time: gemini-2.5-flash was silently wrong on surcharge marginal relief; gemini-3-flash-preview was right on a 7-case sample but took a median ~3 minutes, ~38k thinking tokens and ~$98 per 1,000 requests (reference), and hit the daily quota. A correct LLM answer still cannot be verified without the rule engine. |
| Rule data per FY | **Rule (data)** | The FY 2025-26 change was a data-only edit with 0 code changes and 270/270 on the first run. |
| Plain-language input | **Hybrid** | LLM reading was the only workable approach for Hinglish and free text; Python checks give 0 guesses on 50 descriptions. About 1 call per user conversation. |
| Clarifying questions | **Rule** | What is missing is a fixed dependency table; templated questions are consistent and testable. |
| Explanation text | **Rule** | Generated from the computed Steps, so it cannot disagree with the numbers (an LLM paraphrase could). An optional LLM rewording would be cosmetic only. |
| Drafting next year's rules | **Hybrid (offline)** | An LLM draft is fast, but 2 of 2 compiled drafts had silent tax errors. Use it as a draft only, behind oracle, golden, differential tests and human approval. |

**Cost at 100k users** (one tax answer each, ~2 parser calls per conversation): rules ≈ $0 compute; parser ≈ 200k small calls; **the query-time LLM option would need 100k heavy calls**, about $9,800 at the measured ~$98 per 1,000 (reference prices) and minutes each, roughly 5,000 times the free tier's daily quota.

**Keeping it correct through the next Budget**
1. On Budget day, add `rules/fy2026_27.json` and `provisions/fy2026_27.md` with every changed value citing its clause. FYs are explicit, so a missing file fails loudly instead of silently reusing last year's rules (which was wrong on 207/270 cases).
2. Write hand-worked golden cases for each changed provision before touching the engine. Extend the oracle independently (a different person or method), and regenerate the boundary suite around every new threshold.
3. Optionally let an LLM draft the JSON diff, and treat it as untrusted until golden, oracle and differential tests pass (both LLM drafts here failed silently).
4. Spot-check against the official calculator, then a human approves. CI blocks any FY rule file without passing tests and approval.
5. Monitor production: re-run the suites nightly, and alert on any drift between engine and oracle.
