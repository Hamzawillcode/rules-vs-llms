"""Build docs/revision/phase_01_environment_and_setup.pdf

    python -m docs.revision.src.phase_01

Code snippets come from inspect.getsource() on the real modules and numbers come
from the real manifest / pytest run, so the document cannot drift from the code.
"""
from __future__ import annotations

import inspect
import json
import re
import subprocess
import sys
import textwrap

from docs.revision.src.pdf_kit import (
    DATA_C, EXT_C, LLM_C, RULE_C, P, PageBreak, Spacer, build, bullets, code, diagram, esc, legend, qa, table,
)
from scripts import download_nyc311 as dl
from shared import gemini_client as gc
from shared.config import NYC311_MANIFEST, REPO_ROOT

OUT = REPO_ROOT / "docs" / "revision" / "phase_01_environment_and_setup.pdf"


def src(obj) -> str:
    return textwrap.dedent(inspect.getsource(obj))


def run_tests() -> tuple[str, list[str]]:
    r = subprocess.run([sys.executable, "-m", "pytest", "-rA", "tests"], cwd=REPO_ROOT,
                       capture_output=True, text=True)
    summaries = [s for s in (ln.strip("= ") for ln in r.stdout.splitlines())
                 if re.match(r"\d+ (passed|failed)\b.* in [\d.]+s", s)]
    summary = summaries[-1] if summaries else f"pytest exit code {r.returncode}"
    passed = [ln.split("::")[-1] for ln in r.stdout.splitlines() if ln.startswith("PASSED")]
    return summary, passed


def manifest() -> dict | None:
    return json.loads(NYC311_MANIFEST.read_text()) if NYC311_MANIFEST.exists() else None


def main() -> None:
    m = manifest()
    test_summary, passed = run_tests()
    story: list = []

    # ------------------------------------------------------------------ 0. overview
    story += [
        P("What Phase 1 delivers", "h1"),
        P("Phase 1 builds the foundation that every later measurement depends on: a reproducible Python "
          "environment, safe configuration, a <b>measured</b> Gemini client, a <b>verified</b> NYC 311 "
          "downloader, shared metric helpers, a requirement checklist and a one-command runner. There is no "
          "tax logic or data-quality logic yet. The point of this phase is that later numbers are trustworthy."),
        table([
            ["Deliverable", "File", "Status"],
            ["Requirement checklist (every task + deliverable)", "docs/REQUIREMENTS_CHECKLIST.md", "done"],
            ["Dependencies + env config", "requirements.txt, .env.example, .gitignore", "done"],
            ["Config (paths, env, pricing assumptions)", "shared/config.py", "done, tested"],
            ["Gemini client (retry, throttle, JSON, tokens)", "shared/gemini_client.py", "done, tested offline"],
            ["Gemini live check", "scripts/check_gemini.py", "built; needs your key in .env"],
            ["NYC 311 downloader", "scripts/download_nyc311.py", "done, tested, run live"],
            ["Benchmark + metric helpers", "shared/benchmarking.py, shared/metrics.py", "done, tested"],
            ["One-command runner", "scripts/run_all.py", "skeleton (grows each phase)"],
        ], [70, 65, 35]),
    ]

    # ------------------------------------------------------------------ 1. concepts
    story += [P("1. Concepts used in this phase", "h1"), table([
        ["Concept", "Plain-language meaning", "Where it appears"],
        ["Virtual environment", "An isolated set of packages per project, so versions are pinned and reproducible.", ".venv, requirements.txt"],
        ["12-factor config", "Secrets and machine-specific settings come from environment variables, not code.", ".env, shared/config.py"],
        ["REST API + SoQL", "Socrata exposes datasets over HTTP; SoQL is its SQL-like query language ($select, $where, $order, $limit, $offset, $group).", "download_nyc311.py"],
        ["Pagination", "Fetching a large result in fixed-size pages. Needs a stable sort order or pages can overlap or skip rows.", "download_day()"],
        ["Partitioning", "Splitting a big job into independent pieces (here: days) that can run in parallel, fail alone and resume.", "run(), part_path()"],
        ["Idempotency / resumability", "Re-running produces the same result and skips work already done and verified.", "parts/*.parquet"],
        ["Exponential backoff + jitter", "After a transient failure wait 2s, 4s, 8s... plus a random bit so parallel workers do not retry in lockstep.", "get_with_retry(), _call_with_retry()"],
        ["Error classification", "Retry only errors that can succeed later (429, 5xx, network); fail fast on our own bugs (400/401/403/404).", "gemini_client.py"],
        ["Rate limiting (client-side)", "Spacing requests to stay under the provider's quota, instead of hitting it and being rejected.", "RateLimiter"],
        ["Structured output", "Asking the LLM for JSON that matches a schema, so code (not a human) can consume the answer.", "generate_json()"],
        ["Tokens and cost", "LLMs bill per input/output token; Gemini 2.5 also bills hidden 'thinking' tokens at the output rate.", "LLMResponse.cost_usd()"],
        ["Determinism", "Same input gives the same output every time. Code is deterministic; LLMs at temperature 0 are usually but not guaranteed.", "repeat_for_determinism()"],
        ["Columnar storage (Parquet)", "Compressed, typed, column-oriented file format: far smaller and faster than CSV for analytics.", "nyc311_2023.parquet"],
    ], [33, 92, 45])]

    # ------------------------------------------------------------------ 2. why
    story += [P("2. Why each component is required", "h1"), *bullets([
        "<b>Requirement checklist</b>: the assignment has 6 + 6 tasks and 7 deliverables. Mapping each to a phase "
        "means nothing is silently skipped, and the reviewers' scoring areas are visible while building.",
        "<b>Config module</b>: one place for paths, model name, rate limit and pricing. Changing the model for a "
        "later experiment is an environment change, not a code change.",
        "<b>Gemini client</b>: Tasks A4 and B4 require latency and cost per 1,000 requests / per million rows. "
        "If every call returns its tokens and latency, those numbers come for free and are <i>measured</i>, not guessed. "
        "The free tier has tight per-minute and per-day quotas, so retries and throttling are mandatory.",
        "<b>Downloader</b>: Project B is only credible if the data is complete. The assignment says 'calendar year "
        "2023'; the downloader proves it has every row by checking each day against the server's own count.",
        "<b>Benchmark / metric helpers</b>: 'rupee-exact accuracy', 'detection rate' and 'false-alarm rate' must "
        "mean the same thing in every table. Defining them once prevents subtle inconsistencies.",
        "<b>run_all.py</b>: the submission rule is 'a single command reproduces every number you report'. "
        "Starting the runner on day one means each phase plugs in its steps rather than retrofitting at the end.",
    ])]

    # ------------------------------------------------------------------ 3. architecture
    arch = diagram(170, 92, {
        "env": (2, 70, 32, 16, ".env\nkey, model, rpm", DATA_C),
        "cfg": (46, 70, 38, 16, "shared/config.py\npaths, settings, prices", RULE_C),
        "gem": (96, 70, 40, 16, "shared/gemini_client.py\nretry, throttle, JSON", RULE_C),
        "api": (142, 70, 26, 16, "Gemini API\n(free tier)", EXT_C),
        "chk": (96, 46, 40, 14, "check_gemini.py\nlive readiness test", RULE_C),
        "dl": (46, 22, 38, 16, "download_nyc311.py\nday partitions", RULE_C),
        "soc": (2, 22, 32, 16, "Socrata API\nerm2-nwe9", EXT_C),
        "parts": (96, 22, 40, 16, "raw/nyc311_2023/\n365 day parquet parts", DATA_C),
        "pq": (96, 1, 40, 14, "nyc311_2023.parquet\n+ manifest.json", DATA_C),
        "bm": (142, 40, 26, 20, "benchmarking.py\nmetrics.py\n(used Ph 2-7)", RULE_C),
        "run": (2, 1, 40, 14, "run_all.py\none command", RULE_C),
    }, [
        ("env", "cfg", None, "h"), ("cfg", "gem", None, "h"), ("gem", "api", None, "h"),
        ("chk", "gem", None, "vu"), ("dl", "soc", "HTTP", "h"), ("dl", "parts", "verified", "h"),
        ("parts", "pq", "consolidate", "v"), ("cfg", "dl", "paths", "v"),
    ])
    story += [P("3. Architecture and component interactions", "h1"), arch,
              P("Figure 1: Phase 1 components. Blue = deterministic code, yellow = LLM, green = data, grey = external.", "caption"),
              legend(), Spacer(1, 6),
              P("Every component in Phase 1 is deterministic code. The only LLM-facing piece is a transport layer "
                "(the client), with no task logic. That matches the assignment's theme: infrastructure that must be "
                "exact, auditable and repeatable has no reason to use an LLM.")]

    # ------------------------------------------------------------------ 4. workflows
    flow = diagram(170, 118, {
        "a": (50, 104, 70, 12, "1. Grouped count query\ncount(*) per day for 2023 (1 request)", RULE_C),
        "b": (50, 87, 70, 12, "2. Plan\n365 days; skip days already saved", RULE_C),
        "c": (50, 70, 70, 12, "3. Thread pool (8 workers)\none task per day", RULE_C),
        "d": (50, 53, 70, 12, "4. download_day()\npaged CSV, $order=unique_key", RULE_C),
        "e": (50, 36, 70, 12, "5. check_day()\ncount == server? no dups? right day?", RULE_C),
        "f": (130, 36, 38, 12, "retry day (max 3)\nthen record failure", EXT_C),
        "g": (50, 19, 70, 12, "6. Save day part (parquet)\nonly if verified", DATA_C),
        "h": (50, 2, 70, 12, "7. Consolidate + manifest\nexit 0 only if complete", DATA_C),
    }, [("a", "b", None, "v"), ("b", "c", None, "v"), ("c", "d", None, "v"), ("d", "e", None, "v"),
        ("e", "f", "mismatch", "h"), ("e", "g", "ok", "v"), ("g", "h", None, "v")])
    story += [PageBreak(), P("4. Execution workflow", "h1"), P("4.1 Downloader", "h2"), flow,
              P("Figure 2: download_nyc311 flow. A day that fails verification is never written, so a resumed run retries it.", "caption")]

    gflow = diagram(170, 70, {
        "t": (2, 52, 36, 14, "RateLimiter.wait()\n60/rpm s spacing", RULE_C),
        "c": (48, 52, 40, 14, "models.generate_content\n(temperature 0)", LLM_C),
        "ok": (98, 52, 34, 14, "LLMResponse\ntokens, latency", RULE_C),
        "js": (140, 52, 28, 14, "json.loads\n(+ schema)", RULE_C),
        "e1": (2, 22, 42, 16, "429 'PerDay'\nGeminiQuotaExhausted\n(no retry)", EXT_C),
        "e2": (48, 22, 44, 16, "429 / 5xx / network\nbackoff 2,4,8.. s + jitter\nthen try again", EXT_C),
        "e3": (96, 22, 42, 16, "400/401/403/404\nGeminiCallFailed\n(our bug: no retry)", EXT_C),
        "bad": (142, 22, 26, 16, "bad JSON/empty\nLLMOutputError\n(counted)", EXT_C),
    }, [("t", "c", None, "h"), ("c", "ok", "200", "h"), ("ok", "js", None, "h"), ("c", "e1", None, "v"),
        ("c", "e2", None, "v"), ("c", "e3", None, "v"), ("js", "bad", None, "v")])
    story += [P("4.2 One Gemini call", "h2"), gflow,
              P("Figure 3: life of a call through GeminiClient. Retry (e2) loops back to the throttle.", "caption")]

    # ------------------------------------------------------------------ 5. files / functions
    story += [P("5. Important files, functions and classes", "h1"), table([
        ["Symbol", "File", "Responsibility"],
        ["get_gemini_settings()", "shared/config.py", "Reads GEMINI_API_KEY / MODEL / RPM at call time (so tests can patch env); validates RPM."],
        ["GeminiSettings.__repr__", "shared/config.py", "Masks the key: printing settings shows &lt;set&gt; or &lt;missing&gt;, never the value."],
        ["GeminiClient", "shared/gemini_client.py", "Wraps google-genai. generate_text / generate_json / check_model_available / usage_summary."],
        ["_call_with_retry()", "shared/gemini_client.py", "Throttle, call, classify errors, back off. Returns attempt latency, total latency, attempts."],
        ["LLMResponse", "shared/gemini_client.py", "Text, parsed JSON, input/output/thinking tokens, latency, cost_usd() estimate."],
        ["RateLimiter", "shared/gemini_client.py", "Thread-safe spacing of call starts to 60/rpm seconds."],
        ["fetch_expected_daily_counts()", "scripts/download_nyc311.py", "One grouped SoQL query: the server's row count for each 2023 day."],
        ["download_day()", "scripts/download_nyc311.py", "Paginates one day ($limit/$offset with $order=unique_key) into a DataFrame."],
        ["check_day()", "scripts/download_nyc311.py", "Returns problems: count mismatch, duplicate keys, rows from another day."],
        ["get_with_retry()", "scripts/download_nyc311.py", "HTTP GET with backoff on network/429/5xx; fails fast on other 4xx."],
        ["run()", "scripts/download_nyc311.py", "Orchestrates: plan, parallel download, consolidate, manifest, exit code."],
        ["repeat_for_determinism()", "shared/benchmarking.py", "Calls a function N times and counts distinct outputs (Task A4)."],
        ["confusion() / DetectionCounts", "shared/metrics.py", "TP/FP/FN/TN, detection rate, false-alarm rate (Task B4)."],
    ], [45, 45, 80])]

    # ------------------------------------------------------------------ 6. code
    story += [P("6. Key code, explained", "h1"),
              P("6.1 Verifying a day: how truncation cannot go unnoticed", "h2"), *code(src(dl.check_day)),
              P("The server count is the ground truth. If a page is lost (network hiccup, server cap), "
                "<font face='Courier'>len(df) != expected</font> and the day is retried, never saved. Duplicates "
                "would indicate overlapping pages; stray rows would indicate a wrong date filter (e.g. timezone)."),
              P("6.2 Paging one day with a stable order", "h2"), *code(src(dl.download_day)),
              P("Without <font face='Courier'>$order</font> the database may return rows in a different order on each "
                "request, so offset-based pages could overlap or skip rows. A day (~9k rows) usually fits one page, "
                "and the loop handles the rare day that does not."),
              P("6.3 Gemini retry and error classification", "h2"), *code(src(gc.GeminiClient._call_with_retry)),
              P("Read it as a decision table: daily quota means stop; transient (429/5xx/network) means wait and "
                "retry, preferring the server's own <font face='Courier'>retryDelay</font>; anything else is a "
                "programming or auth error, so retrying would only hide it."),
              P("6.4 Cost of a call (an estimate, labelled as such)", "h2"), *code(src(gc.LLMResponse.cost_usd)),
              P("On the free tier the cash cost is $0, but quota is still scarce. We report the paid-tier equivalent "
                "so a reviewer can compare 'LLM per row' against 'rule per row' at 100k users or 50M rows/day. "
                "Thinking tokens are included because Gemini 2.5 bills them at the output rate.")]

    # ------------------------------------------------------------------ 7. examples
    if m:
        mrows = [["Field", "Value"],
                 ["Rows saved", f"{m['rows']:,}"], ["Server-side expected rows", f"{m['expected_rows_from_server']:,}"],
                 ["Unique unique_key", f"{m['unique_keys']:,}"], ["Days", str(m["days_requested"])],
                 ["created_date range", f"{esc(m['created_min'])} .. {esc(m['created_max'])}"],
                 ["Partial sample?", str(m["partial_sample"])], ["complete_and_verified", f"<b>{m['complete_and_verified']}</b>"],
                 ["Failed days", str(len(m["failed_days"]))], ["Download time (this run)", f"{m['download_seconds']} s"]]
        mtable = table(mrows, [60, 110])
    else:
        mtable = P("<i>No manifest found when this PDF was built.</i>")
    story += [P("7. Practical examples (real output from this repo)", "h1"),
              P("7.1 Probing the API before writing code", "h2"),
              *code("$select=count(*)  $where=created_date in [2023-01-01, 2024-01-01)\n"
                    "-> [{\"count\":\"3224723\"}]\n\n"
                    "one-month ordered CSV query  : HTTP 200 in ~27 s\n"
                    "one-day  ordered CSV query   : HTTP 200 in ~16 s, ~3 MB\n"
                    "whole-year ordered CSV query : timed out at 60 s   -> design: partition by day"),
              P("7.2 Smoke test, then the full download", "h2"),
              *code("$ python -m scripts.download_nyc311 --days 2 --workers 2\n"
                    "WARNING PARTIAL download requested: first 2 of 365 days only\n"
                    "INFO expect 12,889 rows across 2 days\n"
                    "INFO VERIFIED: row count matches server (12,889)  [PARTIAL SAMPLE]\n\n"
                    "$ python -m scripts.download_nyc311          # full year, resumes the 2 days above"),
              P("Manifest of the download on disk when this PDF was built:"), mtable, Spacer(1, 6),
              P("7.3 A real data problem found while downloading", "h2"),
              P("The source text stores the apostrophe in \"Department of Transportation's\" as three characters "
                "<font face='Courier'>a-circumflex, \\x80, \\x99</font>: UTF-8 bytes that were decoded as Latin-1 and "
                "re-encoded (mojibake). On 2023-01-01 alone, 111 of 6,187 resolution descriptions contain it. Because "
                "we decode the CSV explicitly as UTF-8, this is in the source, not in our pipeline. It goes into the Phase 4 profile."),
              P("7.4 Using the Gemini client", "h2"),
              *code('client = GeminiClient()                      # reads .env; raises if key missing\n'
                    'ok, msg = client.check_model_available()   # ask the API, do not assume\n'
                    'r = client.generate_json("What is 1250 + 3750?",\n'
                    '        {"type": "object", "properties": {"sum": {"type": "integer"}}},\n'
                    '        thinking_budget=0)                 # no hidden thinking tokens for a trivial task\n'
                    'r.parsed            -> {"sum": 5000, ...}\n'
                    'r.latency_s, r.input_tokens, r.output_tokens, r.cost_usd()'),
              P("7.5 Tests", "h2"),
              P(f"Result of <font face='Courier'>pytest tests</font> when this PDF was built: <b>{esc(test_summary)}</b>. "
                "The Gemini tests use a fake SDK client but raise the SDK's <i>real</i> ClientError/ServerError "
                "classes, so the error classification is tested against the real exception types. One test is marked "
                "<font face='Courier'>network</font> and calls the live Socrata API."),
              table([["Tests that passed"]] + [[", ".join(passed[i:i + 3])] for i in range(0, len(passed), 3)], [170])]

    # ------------------------------------------------------------------ 8. rules vs LLM lens
    story += [P("8. Why rules here, not an LLM (the assignment's lens)", "h1"), table([
        ["Component", "Choice", "Reason"],
        ["Downloader + verification", "Rule (code)", "Must be exact and repeatable. Correctness is checkable against a server count, so there is nothing for an LLM to add."],
        ["Retry / error classification", "Rule", "The HTTP status code already encodes the decision. An LLM would add latency and nondeterminism to a lookup table."],
        ["Cost and latency accounting", "Rule", "Arithmetic on token counts the API returns, so it is exact and auditable."],
        ["Gemini client", "Transport for LLM", "Holds no task logic. It is the one place LLMs are called, so every call is throttled, timed and costed the same way."],
        ["check_gemini sanity question", "LLM, verified by code", "The script asks the model 1250 + 3750 and code checks the answer. This previews the pattern the project tests: let the LLM speak, let code verify."],
    ], [42, 32, 96])]

    # ------------------------------------------------------------------ 9. decisions
    story += [P("9. Design decisions and trade-offs", "h1"), table([
        ["Decision", "Alternative", "Why this one / cost of it"],
        ["Partition by day + per-day count check", "One paginated year-wide query", "Year-wide ordered query timed out; a day fits one page; failures cost one day; resumable. Cost: 366 requests instead of ~65."],
        ["8 threads", "asyncio / processes", "Work is network-bound (the GIL is released while waiting). Threads are the simplest correct option. More workers risk Socrata throttling."],
        ["Store raw strings", "Let pandas infer types", "Inference silently turns bad values into NaN, losing exactly the quality problems Project B must find. Typing happens in profiling."],
        ["Parquet (zstd)", "CSV", "~5-10x smaller, typed, fast column reads. Cost: not human-readable (use pandas)."],
        ["Keep 12 columns only", "Download all 40+", "Assignment-relevant columns only; less time and disk."],
        ["Retry only transient errors", "Retry everything", "Retrying a 403 or a bad request wastes quota and hides bugs."],
        ["Bad JSON raises, no silent retry", "Retry until valid", "LLM output failures are part of what we measure. Hiding them would flatter the LLM implementations."],
        ["Client-side throttle", "React to 429s only", "Free tier is ~10 RPM; staying under it is cheaper than repeated 429 + backoff."],
        ["Paid-tier price table in config", "Report $0 (free tier)", "$0 hides the real trade-off. Prices are labelled assumptions to re-check."],
        ["google-genai SDK", "google-generativeai", "The older package is deprecated; google-genai is the supported SDK."],
    ], [42, 36, 92])]

    # ------------------------------------------------------------------ 10. Q&A
    story += [P("10. Likely interview questions", "h1"), *qa([
        ("How do you know the 2023 dataset is complete?",
         "Before downloading, one grouped SoQL query returns the server's count for every day. Each day is saved only if "
         "its row count equals that number, it has no duplicate unique_keys, and every row's created_date is on that day. "
         "The manifest records expected vs actual totals and a complete_and_verified flag, and the script exits non-zero otherwise."),
        ("Why did you partition by day instead of using $offset pagination over the year?",
         "I measured it first: a year-wide ordered query timed out at 60s and a month took ~27s, because Socrata sorts the "
         "whole filtered set on every page. A day is ~9k rows and returns in ~16s, so 8 parallel workers finish the year in "
         "minutes, a failure costs one day, and the run is resumable."),
        ("Why is $order=unique_key needed?",
         "Offset pagination is only correct if the order is stable between requests. Otherwise page 2 can repeat or skip "
         "rows from page 1. The duplicate check in check_day would catch that symptom."),
        ("The dataset is live. What if it changes while you download?",
         "Counts and rows could drift for recently edited records. The per-day retry handles a transient mismatch. For "
         "reproducibility the downloaded parquet is the frozen snapshot, and the manifest timestamps it. All later numbers "
         "are computed from that file, not from the live API."),
        ("Why keep every column as a string?",
         "Type inference would silently coerce malformed values (a ZIP like '1000O', a date in another format) to NaN, "
         "which destroys the evidence Project B is supposed to find. Parsing is an explicit, counted step in profiling."),
        ("Which Gemini errors do you retry, and why not all of them?",
         "Per-minute 429s, 5xx and network errors, with exponential backoff, jitter, and the server's retryDelay when it "
         "gives one. Not 400/401/403/404, because those are our bugs or a bad key. Not daily-quota 429s, because nothing "
         "will succeed until the quota resets."),
        ("Why not retry when the LLM returns invalid JSON?",
         "That is an LLM failure mode and part of what the assignment asks us to measure. Retrying silently would "
         "understate the LLM's error rate and overstate its latency advantage. Callers count it."),
        ("Is Gemini deterministic at temperature 0?",
         "Not guaranteed. Temperature 0 makes decoding greedy, but backend batching and floating-point non-associativity "
         "can still change outputs. That is why Task A4 repeats each input 10 times. repeat_for_determinism counts distinct outputs."),
        ("How do you report cost if you are on the free tier?",
         "Every call records input, output and thinking tokens. Cost = tokens x the paid-tier list price in config, "
         "reported explicitly as a paid-tier-equivalent estimate, alongside the measured token counts it is derived from."),
        ("How is the API key protected?",
         ".env is git-ignored, .env.example has an empty value, the key is read at runtime only, and GeminiSettings.__repr__ "
         "masks it, so logs and tracebacks cannot print it. A test asserts the example has no value and .env is ignored."),
        ("Why threads and not asyncio?",
         "The work is waiting on the network, and Python releases the GIL during socket I/O, so threads give real parallelism "
         "here with the least code. requests is synchronous anyway."),
        ("What does 'one command reproduces every number' mean in your repo?",
         "scripts/run_all.py runs registered steps in order and stops at the first failure. Offline steps always run. Steps "
         "needing the network or Gemini quota are opt-in flags, so a reviewer without a key can still reproduce all rule-based numbers."),
    ])]

    # ------------------------------------------------------------------ 11. takeaways
    story += [P("11. Key takeaways for revision", "h1"), *bullets([
        "Measure the API before designing against it. The day-partition design came from three timed curl calls.",
        "Verification beats hope: compare against an independent count (the server's), and make failure loud (exit code + manifest).",
        "Keep raw data raw. Coercion belongs in a step you can count.",
        "Retry transient errors only. Classify by status code, and treat daily quota as terminal.",
        "Every LLM call returns tokens + latency, so cost and speed tables are measured, not estimated.",
        "LLM failures (bad JSON, empty output) are data. Surface them, do not retry them away.",
        "Secrets: env var + .gitignore + masked repr + a test that checks it.",
        "Phase 1 has no LLM in any decision path. That is deliberate and consistent with the assignment's thesis.",
    ])]

    build(OUT, "Phase 1: Environment and Setup", "Rules vs LLMs take-home: revision notes", story)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
