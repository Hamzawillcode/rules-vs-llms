"""Build revision PDFs for phases 3-7 from the live code and results files.

    python -m docs.revision.src.phases_3_7            # all five
    python -m docs.revision.src.phases_3_7 3 5        # selected phases
"""
from __future__ import annotations

import inspect
import json
import sys
import textwrap

from docs.revision.src.pdf_kit import (
    DATA_C, EXT_C, LLM_C, RULE_C, P, PageBreak, Spacer, build, bullets, code, diagram, esc, legend, qa, table,
)
from shared.config import REPO_ROOT, RESULTS_DIR

R = RESULTS_DIR
OUTDIR = REPO_ROOT / "docs" / "revision"


def load(name: str) -> dict:
    p = R / name
    return json.loads(p.read_text()) if p.exists() else {}


A, B, H, PR = load("project_a_metrics.json"), load("project_b_metrics.json"), load("project_b_hybrid.json"), load("project_b_profile.json")
LEDGER = load("llm_usage_ledger.json")


def src(obj, start: str | None = None, end: str | None = None) -> str:
    s = textwrap.dedent(inspect.getsource(obj))
    if start:
        i = s.index(start)
        j = s.index(end, i) if end else len(s)
        s = textwrap.dedent(s[i:j])
    return s


def pct(x, d=0):
    return "n/a" if x is None else f"{100 * x:.{d}f}%"


def n(x, d=0):
    return "n/a" if x is None else f"{x:,.{d}f}"


def common_tail(takeaways: list[str]) -> list:
    return [P("Key takeaways", "h1"), *bullets(takeaways)]


# =========================================================================== PHASE 3
def phase3() -> None:
    from project_a import evaluate as ev
    from project_a.testsuite import generate_cases, oracle
    r24, r25 = A["rules"]["2024-25"], A["rules"]["2025-26"]
    c24, c25 = A["compiled_rules"]["2024-25"], A["compiled_rules"].get("2025-26", {})
    par, par1 = A["parser"], A.get("parser_v1", A["parser"])
    llm = A.get("llm_query_time")
    off = load("official_calculator_check.json") or {"rows": 32, "filled": 0, "matched": 0}
    s: list = []
    s += [P("What Phase 3 delivers", "h1"),
          P("Phase 3 turns 'it works on 8 examples' into evidence: a 200+ case test suite per financial year with "
            "independently computed expected values, 50 plain-language descriptions, the Task A4 measurements of all three "
            "implementations, the FY 2025-26 law change applied to all three (Task 5), and a sheet for the official-calculator check."),
          table([["Deliverable", "Where", "Result"],
                 ["FY 2024-25 suite", "project_a/data/test_cases_fy2024_25.json", f"{r24['n_cases']} cases"],
                 ["FY 2025-26 suite", "project_a/data/test_cases_fy2025_26.json", f"{r25['n_cases']} cases"],
                 ["Independent oracle", "project_a/testsuite/oracle.py", "agrees with all 14 hand-worked cases"],
                 ["50 descriptions", "project_a/data/nl_descriptions.json", f"parser {par['correct']}/50, {par['guessed_when_should_ask']} guesses"],
                 ["Official-calculator sheet", "project_a/data/official_calculator_checks.csv", f"{off['filled']}/{off['rows']} filled (manual step)"],
                 ["Measurements", "project_a/evaluate.py -> results/project_a_metrics.json", "Task A4 table"],
                 ["FY 2025-26 change", "rules/fy2025_26.json, provisions/fy2025_26.md, compiled module", "Task 5 change log"]], [45, 75, 50])]
    s += [P("1. Concepts", "h1"), table([
        ["Concept", "Meaning here"],
        ["Test oracle", "Whatever tells you the right answer for a test. Using the code under test as its own oracle is circular."],
        ["N-version testing", "A second, independently written implementation (different arithmetic, no shared code). Disagreement means at least one is wrong."],
        ["Boundary-value analysis", "Bugs cluster at thresholds, so every limit is tested at -10, at, and +10 rupees."],
        ["Golden cases", "A few cases worked by hand with the working written down; they check the oracle itself."],
        ["Rupee-exact accuracy", "Final total tax equal to the expected value to the rupee (after 288B). Breakdown fields are reported separately."],
        ["Determinism", "Same input, same output, 10 times. Code is; an LLM at temperature 0 is not guaranteed."],
        ["Traceability", "Share of non-zero amounts that carry the legal clause they come from."],
        ["Silent failure", "A wrong answer with no error. The most dangerous failure mode in tax."],
        ["Response cache / replay", "Recorded LLM answers let one command reproduce every number without spending quota."],
    ], [40, 130])]
    s += [P("2. Why an independent oracle", "h1"),
          P("If the rule engine produced the expected values, the suite could only ever say 'the engine agrees with itself'. "
            "The oracle is written differently on purpose: constants inline (not from the JSON), exact rational arithmetic "
            "(<font face='Courier'>Fraction</font>, not Decimal), straight-line formulas. It is first checked against the 14 hand-worked "
            "cases. Then engine and oracle are compared on every field of every case: <b>0 disagreements</b> in both years."),
          *code(src(oracle.oracle, "    tax = _slab(ti, slabs)", "    cess =")),
          P("The surcharge lines are where Gemini went wrong twice. Note <font face='Courier'>prev_rate</font>: the cap is computed at "
            "the threshold with the <i>previous</i> band's rate, because surcharge applies only to income exceeding the threshold.")]
    s += [P("3. How the suite is built", "h1"),
          P("<font face='Courier'>generate_cases.build(fy)</font> creates cases category by category. Each threshold "
            "gets -10 / 0 / +10 rupee variants (gross is set so that <i>taxable</i> income lands exactly on the threshold), then 100 seeded random profiles."),
          *code(src(generate_cases.build, "    # 3. 87A rebate + marginal relief", "    # 5. HRA")),
          table([["Category", "FY 2024-25 rules"]] + [[k, v] for k, v in r24["by_category"].items()], [100, 70])]
    det = llm["determinism"] if llm else None
    s += [P("4. Task A4 measurements", "h1"), table([
        ["", "A. Rules", "B. LLM at query time", "C. Compiled (reviewed)"],
        ["Total tax exact FY24-25", f"{r24['total_tax_exact']}/{r24['n_cases']}", (f"{llm['per_fy']['2024-25']['total_tax_exact']}/{llm['per_fy']['2024-25']['n']} sample" if llm else "pending"), f"{c24['total_tax_exact']}/{c24['n_cases']}"],
        ["Total tax exact FY25-26", f"{r25['total_tax_exact']}/{r25['n_cases']}", (f"{llm['per_fy']['2025-26']['total_tax_exact']}/{llm['per_fy']['2025-26']['n']} sample" if llm else "pending"), f"{c25.get('total_tax_exact', 'n/a')}/{c25.get('n_cases', 'n/a')}"],
        ["10x determinism", r24["deterministic_10x"], (f"{det['distinct_outputs']} distinct outputs / 10" if det else "pending"), c24["deterministic_10x"]],
        ["Latency", f"{n(r24['latency_us_per_request'])} us", (f"p50 {n((llm['latency_s'] or {}).get('p50_ms', 0) / 1000, 1)} s" if llm and llm.get("latency_s") else "pending"), f"{n(c24['latency_us_per_request'])} us"],
        ["Cost / 1,000 requests", "$0", (f"${n(llm.get('ref_cost_per_1000_usd'), 2)} (reference)" if llm else "pending"), "$0"],
        ["Traceability", pct(r24["traceability"]), "model-written, unverified", pct(c24["traceability"])],
    ], [40, 35, 50, 45]),
        P("The LLM was measured on a <b>sample</b> chosen to contain the hardest provisions, because the free tier allows about "
          "20 calls per model per day. Every LLM response is cached in results/llm_cache, so the numbers replay with "
          "<font face='Courier'>LLM_MODE=replay</font> and no quota."),
        *code(src(ev.traceability))]
    s += [P("5. Parser evaluation on 50 descriptions", "h1"), table([
        ["", "v1", "v2 (after error analysis)"],
        ["Correct", f"{par1['correct']}/50", f"{par['correct']}/50"],
        ["Guessed when it should ask", par1["guessed_when_should_ask"], par["guessed_when_should_ask"]],
        ["Asked when complete", par1["asked_when_complete"], par["asked_when_complete"]]], [70, 50, 50]),
        P("v1 failures were all <i>safe</i>: a paraphrased evidence quote was discarded by the anti-hallucination check (D07), "
          "explicit negations ('no rent', 'kiraya nahi deta') were asked about (D15, D20), and a 'was 8 lakh, now 11 lakh' "
          "came back with an unspecified period (D25). v2 adds one deterministic rule (a negated mention means Rs 0) and was "
          "re-scored from the same cached extractions at zero quota. Because it was tuned on the same set, v2 is optimistic.")]
    s += [P("6. Task 5: the law change", "h1"), table([
        ["", "A. Rules", "B. LLM at query time", "C. Compiled"],
        ["Change", "new JSON file, 0 code", "new provisions text", "regenerate + review + approve"],
        ["What broke", "nothing; 270/270 first run", "nothing structural", "raw: surcharge = 0, rounding to rupee, floats, no clauses"],
        ["Silent failures", "stale engine: 207/270 wrong; missing file fails loudly", "self-consistent wrong answers possible", "raw: 164/270 wrong; blocked by golden validation"],
        ["After fix", "270/270", "sample", f"{c25.get('total_tax_exact', 'n/a')}/270"]], [30, 45, 45, 50]),
        P("Operational events during Task 5, all logged in AI_USAGE.md: gemini-3.5-flash returned 503 twice and 504 once; one request hung for "
          "27 minutes because the client had no timeout (now 240 s); the compile was finally done by gemini-3.1-flash-lite in 30 s. An LLM "
          "dependency adds availability risk that the rule path does not have.")]
    s += [P("7. Interview questions", "h1"), *qa([
        ("Why is your expected-value generator not circular?", "It is a second implementation with no shared code, different arithmetic (Fraction) and inline constants, validated against 14 hand-worked cases. The engine is compared to it, not to itself."),
        ("Could the oracle and engine share the same misreading of the law?", "Yes, which is why the hand-worked cases and the official-calculator check exist. N-version testing catches coding errors, not shared misunderstandings."),
        ("Why test at -10, 0 and +10 rupees?", "Off-by-one errors on legal limits ('up to' vs 'exceeding') are the typical bug; Gemini made exactly this error. Ten rupees also respects 288A rounding."),
        ("How did you measure determinism for the LLM?", "The same input, sent 10 times as distinct requests (different cache tags so each was a real call), counting distinct comparable outputs."),
        ("Why sample the LLM instead of running 275 cases?", "The free-tier quota is about 20 calls per model per day. The sample targets the risky provisions; the cost per 1,000 comes from measured tokens."),
        ("What does traceability mean for the LLM?", "It writes 'workings' with clauses, but nothing verifies that the clause supports the number. Rules attach the clause in code."),
        ("What was the most dangerous Task 5 failure?", "Reusing last year's rules: 207/270 new-regime answers wrong with no error. Making the FY explicit turned that into a loud FileNotFoundError."),
        ("Why did the compiled rules fail differently each year?", "Different model, different bugs: a boundary error (2.5-flash) and an omitted provision plus a rounding bug (3.1-flash-lite). Both silent, both caught by golden cases."),
        ("Is v2 of the parser over-fitted?", "Possibly; it is reported next to v1 and labelled optimistic. The fix is a general deterministic rule, not a per-case patch."),
        ("How is the official-calculator check done?", "Manually: the official calculator is an interactive form. The sheet lists 32 cases with our totals; compare reports matches once filled."),
    ])]
    s += common_tail(["Expected values must come from somewhere other than the code under test.",
                      "Boundary cases at every threshold find exactly the errors LLMs make.",
                      "Rules were 545/545 rupee-exact and changed for FY 2025-26 by a data edit only.",
                      "LLM-compiled rules failed silently both years; validation and review are the safety net.",
                      "Cache every LLM response: reproducibility without quota."])
    build(OUTDIR / "phase_03_project_a_testing.pdf", "Phase 3: Project A Testing and Measurement", "Rules vs LLMs take-home: revision notes", s)


# =========================================================================== PHASE 4
def phase4() -> None:
    from project_b.corruption_injector import injector
    from project_b.profiling import profile as prof
    iss = PR.get("issues", {})
    s: list = []
    s += [P("What Phase 4 delivers", "h1"),
          P(f"Project B starts with the data itself: a profile of all {PR.get('rows', 0):,} NYC 311 rows created in 2023 (Task B1), "
            "and a corruption injector that plants each of the 12 problem types into clean batches at a controlled rate, "
            "with ground-truth labels, so detectors can be measured (Task B2).")]
    s += [P("1. Concepts", "h1"), table([
        ["Concept", "Meaning here"],
        ["Data profiling", "Systematically counting nulls, invalid formats, impossible values, duplicates and inconsistencies."],
        ["Data-quality dimensions", "Completeness, validity, consistency, uniqueness, timeliness, privacy."],
        ["Fault injection", "Deliberately corrupting clean data so you know exactly which rows are bad: the only way to measure detection rate."],
        ["Ground-truth labels", "Per row (row-level problems) or per batch (schema problems)."],
        ["Clean pool", "Rows passing every profile check, so injected problems are the only problems."],
        ["Controlled rate", "Each problem at e.g. 5% of rows, seeded, so results are reproducible."],
    ], [40, 130])]
    rows = [["Issue (real 2023 data)", "Count", "%"]] + [[esc(k), n(v.get("count")), str(v.get("pct", ""))] for k, v in iss.items()]
    s += [P("2. What profiling found", "h1"), table(rows, [95, 40, 35]),
          P("<b>Most instructive finding:</b> a phone regex matches 108,680 rows, but they are only 53 distinct numbers, almost "
            "all agency hotlines (212-639-9675 appears 92,556 times). A regex-only PII check would flood the team with false alarms, "
            "so the PII rule uses a frequency-derived allowlist. Also: 75,829 mojibake texts (double-encoded UTF-8 in the source), "
            "20,227 rows identical except for the key, 4,313 closed-before-created, 20,251 'Closed' rows with no closed date."),
          *code(src(prof.profile, '    phones = res.str.extract', '    desc = df["descriptor"]'))]
    s += [P("3. The injector", "h1"), table([
        ["Type", "How it is injected", "Label"],
        ["a renamed/dropped column", "rename (e.g. incident_zip to zip_code) or drop a column", "batch"],
        ["b type change", "latitude / longitude / unique_key arrive as strings", "batch"],
        ["c date format switch", "from a random point on, created_date in MM/DD/YYYY or DD-MM-YYYY", "rows after the switch"],
        ["d lat/lon swap", "swap the two values on 5% of rows", "row"],
        ["e exact duplicates", "append copies of 5% of rows", "the copies"],
        ["f near duplicates", "copy with new key, time +5..600 s, descriptor case/spacing changed", "the copies"],
        ["g null spike", "80% of one agency's rows lose resolution, closed date, ZIP", "nulled rows"],
        ["h closed < created", "closed set 1 h - 30 days before created", "row"],
        ["i ZIP vs borough", "ZIP replaced by one from another borough", "row"],
        ["j complaint vs descriptor", "descriptor taken from a different complaint type", "row"],
        ["k resolution vs status", "status flipped to Open, or Closed with an 'still open' text", "row"],
        ["l PII", "appended phone / email / 'tenant John Smith'", "row"]], [38, 100, 32]),
          *code(src(injector._near_duplicates)),
          P("Batches arrive in an <b>ingest schema</b> (unique_key int64, coordinates float64, other columns text), so type changes are "
            "detectable. The clean pool keeps 2.79M of 3.22M rows. Reference statistics are fitted on 300k clean rows that never appear in test batches.")]
    s += [P("4. Interview questions", "h1"), *qa([
        ("Why inject problems instead of only using real ones?", "Real problems have no labels, so you cannot measure detection or false alarms. Injection gives exact ground truth; the real issues are reported separately."),
        ("Why build batches only from clean rows?", "Otherwise a detector 'false alarm' might be a real problem. The clean pool excludes every profiled issue."),
        ("Is 5% realistic?", "It is a controlled test rate. The hybrid run uses 1% per type in a mixed batch to look more like production."),
        ("Why are some labels per batch?", "A renamed column or a type change affects the whole batch; there is no 'bad row'."),
        ("What did the PII profiling teach you?", "Pattern-matching without context produces false alarms: the 'phones' are agency hotlines. Frequency is the context."),
        ("How do you avoid the injector being too easy?", "Near-duplicates change time and text; PII includes names without a title; the contradiction texts are paraphrases. Rules still missed some, which shows the injector is not trivial."),
    ])]
    s += common_tail(["Profile first: counts and examples tell you which checks matter.",
                      "A naive PII regex would raise 108k false alarms; frequency context fixes it.",
                      "Injection plus labels is what makes 'detection rate' a measurement, not an opinion.",
                      "Keep reference data and test batches disjoint."])
    build(OUTDIR / "phase_04_project_b_data_profiling.pdf", "Phase 4: Project B Profiling and Injector", "Rules vs LLMs take-home: revision notes", s)


# =========================================================================== PHASE 5
def phase5() -> None:
    from project_b.detectors.llm import llm_review
    from project_b.detectors.rules import rules as R
    from project_b.detectors.statistical import stats as S
    letters = "abcdefghijkl"
    probs = list(B.get("rules", {}).keys())

    def cell(fam, p):
        m = B.get(fam, {}).get(p)
        if not m or "error" in m:
            return "-" if not m else "error"
        return f"{pct(m['detection_rate'])} / {pct(m['false_alarm_rate'], 2)}"
    rows = [["Problem", "Rules det / FA", "Stats det / FA", "LLM det / FA"]] + [[f"{l}) {esc(p)}", cell("rules", p), cell("stats", p), cell("llm", p)] for l, p in zip(letters, probs)]
    ls = B.get("llm", {}).get("_summary", {})
    s: list = []
    s += [P("What Phase 5 delivers", "h1"),
          P("For each of the 12 problem types, three detectors: declarative rules, statistics/ML, and LLM review. All return the same "
            "Detection object (flagged rows, batch flag, alert messages), so detection rate, false-alarm rate, throughput, cost and "
            "explainability are measured identically.")]
    s += [P("1. Results", "h1"), table(rows, [60, 37, 37, 36]),
          P(f"LLM review ({esc(ls.get('model', 'n/a'))}): {n(ls.get('calls'))} calls, {n(ls.get('rows_reviewed'))} rows reviewed, "
            f"{n(ls.get('tokens_per_row'))} tokens per row, about ${n(ls.get('ref_cost_per_million_rows_usd'))} per million rows (reference estimate), "
            f"{n(ls.get('throughput_rows_per_s'), 2)} rows/s. Rules and statistics run at roughly 10^4 - 10^6 rows/s at $0.")]
    s += [P("2. The three families", "h1"), table([
        ["", "Rules", "Statistics / ML", "LLM review"],
        ["Knowledge", "facts true by definition (schema, ISO date, NYC box, ZIP geography, date order, regex)", "learned from 300k clean rows (fingerprints, null rates, P(x|y), classifier, vocabulary)", "general world knowledge + a taxonomy in the prompt"],
        ["Explains itself", "exact condition", "score vs threshold", "fluent prose, unverifiable"],
        ["Deterministic", "yes", "yes (seeded)", "no"],
        ["Cost / speed", "$0, fastest", "$0, fast; fitting once", "tokens per row, seconds per call"],
        ["Fails when", "the definition is fuzzy (wording, names)", "baseline drifts; out-of-range data for trees", "too many rows; subtle multi-row patterns"]], [26, 48, 48, 48])]
    s += [P("3. Code walkthrough", "h1"),
          P("Rule: closed before created", "h2"), *code(src(R.r_closed_before_created)),
          P("Statistic: agency null spike (binomial z-test against that agency's own history)", "h2"), *code(src(S.s_null_spike)),
          P("Statistic: coordinates (robust z) - and the rejected IsolationForest", "h2"), *code(src(S.s_lat_lon)),
          P(f"IsolationForest trained on in-range NYC points detected {pct(B.get('stats_alternatives', {}).get('lat_lon_swap_isolation_forest', {}).get('detection_rate'))} "
            "of swaps: tree splits are drawn inside the training range, so a far-away point is isolated no faster than an edge point. A robust z-score detected 100%."),
          P("LLM review prompt (one call, 30 rows, all 12 types)", "h2"), *code(llm_review.PROMPT)]
    s += [P("4. What went wrong and what it taught", "h1"), *bullets([
        "First LLM run: all 14 calls failed with 400 because thinking_budget=0 is rejected by Gemini 3.x; no fail-fast, so 14 of 18 budgeted calls were spent. Now: one test call before any loop, and abort on the first non-retryable error.",
        "First stats run: schema and type detectors alarmed on every clean batch (fingerprint matching of high-cardinality columns; int64 vs int). Fixed by matching only categorical columns and comparing value kinds.",
        "The per-model budget cap is what kept a bug from exhausting the whole quota.",
    ])]
    s += [P("5. Interview questions", "h1"), *qa([
        ("Where did rules win?", "Everything with a crisp definition: schema, types, date format, coordinates, duplicates, date order, ZIP geography. 100% detection, ~0 false alarms, exact explanations, $0."),
        ("Where did statistics beat rules?", "Null spikes (each agency's own baseline instead of a fixed 50%), descriptor plausibility, and PII names via out-of-vocabulary pairs."),
        ("Where did the LLM help?", "Semantic contradictions between free text and status, where keyword rules and the classifier were weakest. See the measured row."),
        ("Why not let the LLM review every row?", f"About ${n(ls.get('ref_cost_per_million_rows_usd'))} per million rows and {n(ls.get('throughput_rows_per_s'), 2)} rows/s versus $0 and 10^5 rows/s; at 50M rows/day that is cost and latency the CFO dashboard cannot carry."),
        ("How do you measure LLM false alarms?", "Clean 30-row samples: any flag of a given type on a clean row counts."),
        ("Why did IsolationForest fail?", "It isolates by random splits within the training range; values beyond the range are not special to it."),
        ("Why is explainability a metric?", "A CFO-facing block needs a cause someone can verify. Rules give it exactly; LLM prose cannot be checked automatically."),
    ])]
    s += common_tail(["Same interface for all detectors makes the comparison fair.",
                      "Rules dominate crisp checks; statistics win where a baseline matters; the LLM only where meaning matters.",
                      "Always one live test call before a loop, and fail fast on non-retryable errors."])
    build(OUTDIR / "phase_05_project_b_detectors.pdf", "Phase 5: Project B Detectors", "Rules vs LLMs take-home: revision notes", s)


# =========================================================================== PHASE 6
def phase6() -> None:
    from project_b.hybrid import pipeline as hp
    v = H.get("variants", {})
    flow = diagram(170, 62, {
        "in": (0, 44, 30, 14, "batch\n(2,000 rows)", DATA_C),
        "s1": (38, 44, 40, 14, "Stage 1: RULES\nevery row", RULE_C),
        "s2": (86, 44, 40, 14, "Stage 2: STATS\nper batch", RULE_C),
        "s3": (134, 44, 36, 14, "Stage 3: LLM\ncandidates only", LLM_C),
        "un": (134, 20, 36, 14, "LLM down / over\nbudget: UNCONFIRMED", EXT_C),
        "out": (60, 4, 60, 12, "alerts with reasons -> dashboard gate / review queue", DATA_C)},
        [("in", "s1", None, "h"), ("s1", "s2", None, "h"), ("s2", "s3", None, "h"), ("s3", "un", None, "v")])
    rows = [["Check", "Owner"] + list(v)]
    first = next(iter(v.values()), {})
    for p in first.get("per_type", {}):
        rows.append([esc(p), first["per_type"][p]["owner"]] + [f"{pct(v[k]['per_type'][p]['detection_rate'])} / {v[k]['per_type'][p]['false_alarms_in_mixed_batch']} FA" for k in v])
    s2 = H.get("stage2_only_status", {})
    s: list = [P("What Phase 6 delivers", "h1"),
               P("One pipeline that uses, for each check, the family that won its measurement: rules on every row, statistics per batch, "
                 "and the LLM only on rows statistics already flagged for the one semantic check. If the LLM is unavailable, candidates are kept as UNCONFIRMED."),
               flow, P("Figure: hybrid pipeline.", "caption"), legend()]
    s += [P("1. End-to-end result (mixed batch: 6 row-level problems at 1% each)", "h1"), table(rows, [55, 25] + [90 // max(1, len(v))] * len(v)),
          P(f"Stage 2 alone on resolution vs status: {pct(s2.get('detection_rate'))} detection, {s2.get('false_alarms_in_mixed_batch')} false alarms. "
            "v1 used the generic 12-type reviewer on candidates and rejected most true contradictions (it reports only the most glaring issue per call). "
            "v2 asks one targeted yes/no question per candidate, sending only status and resolution text.")]
    for k, d in v.items():
        llm = d.get("llm", {})
        s += [P(f"{esc(k)}: {llm.get('calls')} LLM calls for {llm.get('rows_sent_to_llm')} of {H.get('batch_rows')} rows "
                f"({pct(d.get('share_of_rows_sent_to_llm'), 1)}); rules+stats {n(d.get('rows_per_s_rules_and_stats'))} rows/s.")]
    s += [P("2. Code walkthrough", "h1"), *code(src(hp.run, "    t0 = time.perf_counter()\n    status_det", "    dets[\"resolution_status_contradiction\"] = status_det")),
          P("The except branch is the fail-safe: a budget or outage error never removes an alert, it downgrades it to UNCONFIRMED.")]
    s += [P("3. Interview questions", "h1"), *qa([
        ("Why is the LLM last?", "It is the most expensive and least deterministic stage, so it only sees rows cheaper stages could not settle: about 4% of the batch here."),
        ("What if Gemini is down?", "Candidates stay flagged as UNCONFIRMED with an explicit alert. Silently dropping them would hide real problems from the CFO."),
        ("Why did the generic reviewer lose recall?", "Asked about 12 problem types over 30 full rows, it reports a few salient issues. A narrow question over two fields gets a decision per row."),
        ("How would you tune stage 2?", "Its job is recall: a loose classifier threshold plus keyword rules; the LLM restores precision. Tune against a false-alarm budget per tenant."),
        ("What does the hybrid cost?", "Rules and stats: $0 at tens of thousands of rows/s. LLM: a few calls per 2,000-row batch, capped per day."),
    ])]
    s += common_tail(["Each check is owned by the family that won its measurement.",
                      "LLM on candidates only; ask it narrow questions.",
                      "Fail safe: unavailable LLM means UNCONFIRMED, never silence."])
    build(OUTDIR / "phase_06_hybrid_pipeline.pdf", "Phase 6: Hybrid Data-Quality Pipeline", "Rules vs LLMs take-home: revision notes", s)


# =========================================================================== PHASE 7
def phase7() -> None:
    from shared import llm_cache
    day = next(iter(LEDGER.values()), {}) if LEDGER else {}
    usage = [["purpose | model", "live calls today"]] + [[esc(k), str(v)] for k, v in sorted(day.items())]
    s: list = [P("What Phase 7 delivers", "h1"),
               P("The submission: measurements consolidated into RESULTS_A.md, RESULTS_B.md and DECISION_MATRIX.md (all generated from results/*.json), "
                 "the final architectures for 100,000 tax users and 50M rows/day, one-command reproduction, the AI usage log and the GitHub repository.")]
    s += [P("1. Final architecture: tax (100k users)", "h1"), table([
        ["Component", "Label", "Evidence"],
        ["Plain-language parser", "Hybrid", f"{A['parser']['correct']}/50, {A['parser']['guessed_when_should_ask']} guesses"],
        ["Clarifying questions", "Rule", "fixed dependency table"],
        ["Tax computation", "Rule", f"{A['rules']['2024-25']['total_tax_exact']}/275 + {A['rules']['2025-26']['total_tax_exact']}/270, ~40 us, deterministic"],
        ["Rule values per FY", "Rule (data)", "FY 2025-26 = data-only edit, 270/270 first run"],
        ["Explanation", "Rule", "100% clause traceability"],
        ["Next Budget's rules", "Hybrid (offline)", "LLM drafts failed silently twice; tests + human approval required"]], [50, 30, 90])]
    s += [P("2. Final architecture: data quality (50M rows/day, 120 customers)", "h1"), *bullets([
        "Rules inline at ingest, as per-tenant configuration (column maps, types, allowed values) generated at onboarding.",
        "Statistics per tenant and segment on rolling baselines, thresholds tuned to a false-alarm budget.",
        "LLM only as a capped confirmation step on statistical candidates; batch API and caching of repeated texts; UNCONFIRMED when capped.",
        "An LLM may propose column mappings for a new customer once, reviewed by a person (same pattern as compiled tax rules).",
        "Rule alerts with exact causes can block a dashboard refresh; statistical/LLM alerts go to ranked review queues."])]
    s += [P("3. Reproducibility and quota discipline", "h1"),
          P("Every live LLM response is saved under results/llm_cache (key = hash of model, prompt, config, tag). "
            "<font face='Courier'>python -m scripts.run_all</font> runs with LLM_MODE=replay by default, so it reproduces every number "
            "without spending quota; <font face='Courier'>--live</font> refreshes. A per-(purpose, model) daily budget makes it impossible "
            "for Project A to spend Project B's reserved models."),
          *code(src(llm_cache.CallBudget, "    def remaining", "    def record")),
          table(usage, [110, 60])]
    s += [P("4. Interview questions", "h1"), *qa([
        ("Summarise your thesis in one sentence.", "Use deterministic code wherever the answer is defined by a rule or a threshold, statistics where it is defined by a baseline, and an LLM only where meaning has to be read, and then behind verification."),
        ("What would you change if the requirement became real-time?", "Rules and stats already run inline; the LLM confirmation moves to an async review queue so the user never waits on it."),
        ("What if the LLM got 10x cheaper?", "Cost stops being the argument; determinism, auditability and silent errors remain. The tax engine stays rule-based; LLM use in parsing and confirmation could widen."),
        ("What if a new problem type appears?", "Profile it, try a rule first, measure; add a statistic if the definition is a baseline; LLM only if both fail on semantics."),
        ("How do you defend the LLM sample sizes?", "They are reported with their size and the free-tier reason; the cache lets anyone replay them; conclusions only rely on the direction of large effects (e.g. microseconds vs tens of seconds, silent errors present)."),
        ("Which AI mistake was most instructive?", "Both LLM-compiled rule sets were silently wrong; and the AI-written client lacked a timeout and fail-fast. The fixes were tests and guard rails, not more prompting."),
    ])]
    s += common_tail(["Every number in the submission is generated from a results file.",
                      "Replayable LLM cache = one command, zero quota.",
                      "The rule-vs-LLM choices harden at scale; the LLM share must stay small.",
                      "Know the incident log: it is the best evidence of engineering judgement."])
    build(OUTDIR / "phase_07_benchmarking_and_final_architecture.pdf", "Phase 7: Benchmarking and Final Architecture", "Rules vs LLMs take-home: revision notes", s)


PHASES = {"3": phase3, "4": phase4, "5": phase5, "6": phase6, "7": phase7}

if __name__ == "__main__":
    for k in (sys.argv[1:] or list(PHASES)):
        PHASES[k]()
        print(f"built phase {k}")
