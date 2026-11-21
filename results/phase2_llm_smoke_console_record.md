# Phase 2: live LLM-at-query-time smoke run (console transcription)

**Status:** the raw per-case JSON from this run (2026-11-21 ~10:35 UTC) was overwritten by a bug in
`project_a/smoke_golden.py`, which wrote a partial offline run over the same output file. That bug is now
fixed (results merge per implementation). The figures below are copied from that run's console output, not regenerated.
Re-run `python -m project_a.smoke_golden --only llm_query_time` when the free-tier quota resets to
restore the raw file. Phase 3 replaces this smoke check with the full measurement.

| Item | Value (console) |
|---|---|
| Model | gemini-2.5-flash, temperature 0, default (dynamic) thinking |
| Golden cases with exact total tax | 7 / 8 |
| Failed case | G5_surcharge_marginal_relief_50L: old.surcharge exp 24,500 got 1,32,300; old.total_tax exp 14,01,400 got 15,13,510; new.surcharge exp 7,000 got 1,19,300; new.total_tax exp 12,48,000 got 13,64,790 |
| Internal-consistency flags raised | 0 of 8 (the G5 error is arithmetically self-consistent, so it is silent) |
| Latency per request (s) | min 23.1, median 30.7, max 47.4 |
| Mean tokens per request | input 2,547; output 2,790; thinking 4,935 |
| Mean est. paid-tier cost per request | $0.0201 (estimate from list prices in shared/config.py) |
| Wall time for 8 requests | 4 min 11 s (includes the 6 s/request client throttle) |
