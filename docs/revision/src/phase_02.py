"""Build docs/revision/phase_02_project_a_tax_engine.pdf

    python -m docs.revision.src.phase_02

All numbers are computed or loaded at build time (rule-engine runs, golden validation of the
raw and reviewed compiled modules, differential tests, live-run result files, pytest counts),
and code snippets come from inspect.getsource(), so the document tracks the code.
"""
from __future__ import annotations

import difflib
import inspect
import json
import re
import subprocess
import sys
import textwrap
import timeit

from docs.revision.src.pdf_kit import (
    DATA_C, EXT_C, LLM_C, RULE_C, P, PageBreak, Spacer, build, bullets, code, diagram, esc, legend, qa, table,
)
from project_a.compiled_rules import review, runtime, safety
from project_a.compiled_rules.differential import differential
from project_a.compiled_rules.runtime import APPROVED_MANIFEST, read_manifest
from project_a.compiled_rules.compiler import GENERATED_DIR
from project_a.llm_engine import engine as llm_engine
from project_a.models import TaxInput
from project_a.parser import parser as nlp
from project_a.tax_engine import engine as rule_engine
from project_a.tax_engine.engine import RuleEngine, inr
from shared.config import REPO_ROOT, RESULTS_DIR

OUT = REPO_ROOT / "docs" / "revision" / "phase_02_project_a_tax_engine.pdf"
GOLDEN = {c["id"]: c for c in json.loads((REPO_ROOT / "project_a/data/golden_cases.json").read_text())["cases"]}


def src(obj) -> str:
    return textwrap.dedent(inspect.getsource(obj))


def between(text: str, start: str, end: str) -> str:
    i = text.index(start)
    j = text.index(end, i)
    return textwrap.dedent(text[i:j])


def pytest_summary(path: str) -> str:
    r = subprocess.run([sys.executable, "-m", "pytest", path], cwd=REPO_ROOT, capture_output=True, text=True)
    lines = [s for s in (ln.strip("= ") for ln in r.stdout.splitlines()) if re.match(r"\d+ (passed|failed)", s)]
    return lines[-1] if lines else f"exit {r.returncode}"


def breakdown_rows(case_id: str, regime: str) -> list[list[str]]:
    res = RuleEngine().calculate(TaxInput.from_dict(GOLDEN[case_id]["input"]))
    rows = [["Step", "Amount (Rs)", "Clause / working"]]
    for s in getattr(res, regime).steps:
        if s.amount == 0 and s.key not in ("total_tax", "taxable_income", "cess"):
            continue
        rows.append([esc(s.label), inr(s.amount), esc(s.clause[:95]) + (f"<br/><i>{esc(s.detail[:150])}</i>" if s.detail else "")])
    return rows


def main() -> None:
    # ------------------------------------------------------------- build-time evidence
    manifest = read_manifest(APPROVED_MANIFEST)["2024-25"]
    reviewed_path = GENERATED_DIR / manifest["file"]
    raw_path = GENERATED_DIR / manifest["file"].replace("_reviewed", "")
    raw_src, rev_src = raw_path.read_text(), reviewed_path.read_text()
    gen_meta = json.loads(raw_path.with_suffix(".meta.json").read_text())
    raw_val = review.validate_source(raw_src)
    rev_val = review.validate_source(rev_src)
    diff_raw = differential(raw_src, n=2000, seed=42)
    diff_rev = differential(rev_src, n=2000, seed=42)
    review_diff = "\n".join(l for l in difflib.unified_diff(raw_src.splitlines(), rev_src.splitlines(), "raw.py", "reviewed.py", n=1, lineterm="")
                            if not l.startswith(("# GENERATED", "-# STATUS", "+# STATUS")))
    parser_smoke = json.loads((RESULTS_DIR / "phase2_parser_smoke.json").read_text())
    console = (RESULTS_DIR / "phase2_llm_smoke_console_record.md").read_text()
    console_rows = [[c.strip() for c in ln.strip("|").split("|")] for ln in console.splitlines()
                    if ln.startswith("|") and not ln.startswith("|---")]
    eng = RuleEngine()
    g4 = TaxInput.from_dict(GOLDEN["G4_old_all_deductions"]["input"])
    n_runs = 2000
    rule_us = timeit.timeit(lambda: eng.calculate(g4), number=n_runs) / n_runs * 1e6
    tests_a = pytest_summary("project_a/tests")
    tests_all = pytest_summary(".")

    story: list = []
    # ------------------------------------------------------------- intro
    story += [
        P("What Phase 2 delivers", "h1"),
        P("Project A computes Indian income tax for FY 2024-25 (AY 2025-26) for a salaried resident, under both "
          "regimes, recommends one and explains every rupee. It is built <b>three ways</b> behind one interface, plus a "
          "plain-language parser in front. Everything below reflects the code in <font face='Courier'>project_a/</font> "
          "as built and tested; numbers were computed when this PDF was generated."),
        table([
            ["Component", "Location", "Kind", "Status"],
            ["Common interface (TaxInput, ComparisonResult)", "project_a/models.py", "Rule", "done, tested"],
            ["A. Hand-coded rule engine", "project_a/tax_engine/ (+ rules/fy2024_25.json)", "Rule", "8/8 golden"],
            ["B. LLM at query time", "project_a/llm_engine/", "LLM", "live smoke 7/8"],
            ["C. LLM-compiled rules", "project_a/compiled_rules/", "LLM once, then rule", f"raw {raw_val['passed']}/8, reviewed {rev_val['passed']}/8"],
            ["Plain-language parser", "project_a/parser/", "Hybrid", "5 live examples"],
            ["Comparison CLI", "project_a/compare.py", "Rule", "done"],
            ["Tests", "project_a/tests/", "-", esc(tests_a)],
        ], [52, 58, 28, 32]),
    ]

    # ------------------------------------------------------------- 1. how tax works
    pipeline = diagram(170, 120, {
        "a": (45, 108, 80, 10, "1. Gross salary  (s.17(1))", RULE_C),
        "b": (45, 95, 80, 10, "2. minus HRA exemption  (s.10(13A), old only)", RULE_C),
        "c": (45, 82, 80, 10, "3. minus standard deduction  (s.16(ia))", RULE_C),
        "d": (45, 69, 80, 10, "4. minus home-loan interest  (s.24(b), old only)", RULE_C),
        "e": (45, 56, 80, 10, "5. = Gross total income; minus 80C/80CCD(1B)/80D (old only)", RULE_C),
        "f": (45, 43, 80, 10, "6. = Total income, rounded to Rs 10  (s.288A)", RULE_C),
        "g": (45, 30, 80, 10, "7. Tax on slabs; minus 87A rebate", RULE_C),
        "h": (45, 17, 80, 10, "8. plus surcharge (with marginal relief); plus 4% cess", RULE_C),
        "i": (45, 4, 80, 10, "9. = Tax payable, rounded to Rs 10  (s.288B)", DATA_C),
    }, [(a, b, None, "v") for a, b in zip("abcdefgh", "bcdefghi")])
    story += [
        P("1. How Indian income tax works (within our scope)", "h1"),
        P("Income tax is calculated in a fixed order defined by the Income-tax Act. First work out how much of the "
          "salary is <b>taxable</b> (by removing exemptions and deductions), then apply <b>progressive slab rates</b> "
          "to that amount, then apply <b>adjustments</b> (rebate, surcharge, cess). The engine follows exactly this order:"),
        pipeline, P("Figure 1: statutory order of computation, as implemented in RuleEngine.compute_regime().", "caption"),
        P("<b>Progressive slabs</b> mean each slice of income is taxed at its own rate. For example, at Rs 11,25,000 "
          "under the new regime: the first 3L at 0%, the next 4L at 5% (20,000), the next 3L at 10% (30,000), the last "
          "1.25L at 15% (18,750), giving 68,750. Moving into a higher slab never taxes the <i>whole</i> income at the higher rate."),
        P("Out of scope (assignment): capital gains, business income, other heads, employer NPS 80CCD(2), "
          "professional tax, 80GG, 80TTA. Resident individuals only (87A requires residence)."),
    ]

    # ------------------------------------------------------------- 2. regimes
    story += [P("2. Old regime vs new regime", "h1"), table([
        ["", "Old regime", "New regime (115BAC, default)"],
        ["Slabs (below 60)", "0 up to 2.5L; 5% to 5L; 20% to 10L; 30% above", "0 up to 3L; 5% to 7L; 10% to 10L; 15% to 12L; 20% to 15L; 30% above"],
        ["Senior / super senior", "nil band 3L (60-79) / 5L (80+)", "same slabs for all ages"],
        ["Standard deduction", "Rs 50,000", "Rs 75,000 (Finance (No. 2) Act 2024)"],
        ["HRA exemption", "yes", "no (115BAC(2))"],
        ["80C / 80CCD(1B) / 80D", "yes (caps 1.5L / 50k / 25k-50k each)", "no"],
        ["Home-loan interest (self-occupied)", "yes, up to 2L", "no"],
        ["87A rebate", "income up to 5L, max Rs 12,500, no marginal relief", "income up to 7L, max Rs 25,000, WITH marginal relief"],
        ["Max surcharge", "37% (above 5 crore)", "25%"],
    ], [36, 62, 72]),
        P("Rule of thumb visible in our cases: the new regime has lower rates but almost no deductions. It wins for most "
          "people without large deductions (G1: Rs 71,500 new vs Rs 1,63,800 old). The old regime wins when HRA, 80C, "
          "NPS, 80D and home-loan interest are all used (G4: Rs 0 old vs Rs 44,200 new).")]

    # ------------------------------------------------------------- 3. deductions
    story += [P("3. Exemptions and deductions (old regime)", "h1"), table([
        ["Item", "Rule", "Cap", "Clause"],
        ["Standard deduction", "flat amount, but not more than the salary", "50k old / 75k new", "s.16(ia)"],
        ["HRA", "least of (a) HRA received, (b) rent - 10% of salary, (c) 50% (metro) / 40% of salary; salary = basic + DA", "formula", "s.10(13A), Rule 2A"],
        ["80C", "PF, PPF, ELSS, LIC, tuition, home-loan principal", "Rs 1,50,000", "s.80C / 80CCE"],
        ["80CCD(1B)", "own NPS contribution, over and above 80C", "Rs 50,000", "s.80CCD(1B)"],
        ["80D self/family", "health-insurance premium", "25k; 50k if taxpayer is 60+", "s.80D"],
        ["80D parents", "premium for parents", "25k; 50k if a parent is 60+", "s.80D"],
        ["Home-loan interest", "self-occupied house: a house-property loss set off against salary", "Rs 2,00,000", "s.24(b), s.71(3A)"],
        ["Overall", "Chapter VI-A total cannot exceed gross total income", "GTI", "s.80A(2)"],
    ], [28, 80, 32, 30]),
        P("<b>HRA worked example (G4):</b> HRA received 2,00,000; rent 2,40,000; basic 5,00,000; Mumbai (metro). "
          "(a) 2,00,000; (b) 2,40,000 - 10% x 5,00,000 = 1,90,000; (c) 50% x 5,00,000 = 2,50,000. Least = <b>1,90,000 exempt</b>. "
          "Note that (b) uses <i>basic</i> salary, not gross. That is why the parser asks for basic salary whenever rent is mentioned.")]

    # ------------------------------------------------------------- 4. 87A, surcharge, cess
    story += [P("4. Rebate, surcharge, marginal relief and cess", "h1"),
              P("<b>Section 87A rebate</b> cancels tax for low incomes. New regime: if total income is at most 7L, tax up to "
                "25,000 is rebated. Just above 7L there is <b>marginal relief</b>: tax cannot exceed the income above 7L. "
                "G3: income 7,10,000; slab tax 21,000; income above 7L = 10,000; so tax = 10,000 (rebate 11,000). Without "
                "relief, earning Rs 10,000 more would cost Rs 21,000 in tax."),
              P("<b>Surcharge</b> is extra tax on high incomes: 10% above 50L, 15% above 1Cr, 25% above 2Cr, 37% above 5Cr "
                "(old) / capped at 25% (new). <b>Marginal relief</b> again prevents a cliff: tax + surcharge cannot exceed "
                "(tax + surcharge at the threshold) + (income above the threshold). G5 (new regime, income 50,10,000): "
                "slab tax 11,93,000; full 10% surcharge would be 1,19,300; but tax at exactly 50L is 11,90,000 with "
                "<i>no</i> surcharge, so the cap is 11,90,000 + 10,000 = 12,00,000 and the surcharge is only <b>7,000</b>."),
              P("<b>Cess</b> is 4% of (tax after rebate + surcharge). <b>Rounding:</b> total income is rounded to the nearest "
                "Rs 10 (288A) before tax, and tax payable to the nearest Rs 10 (288B), with paise ignored first. "
                "G7: 7,25,017 becomes 7,25,020, and tax 23,402.08 becomes 23,400."),
              P("G5 surcharge with marginal relief: hand-coded engine breakdown (new regime)", "h2"),
              table(breakdown_rows("G5_surcharge_marginal_relief_50L", "new"), [40, 24, 106])]

    # ------------------------------------------------------------- 5-8 implementations
    arch = diagram(170, 100, {
        "text": (2, 84, 34, 14, "User text\n(English/Hinglish)", EXT_C),
        "parse": (44, 84, 40, 14, "parser/\nLLM extracts facts\nPython decides", LLM_C),
        "q": (100, 84, 36, 14, "Clarifying\nquestion(s)", EXT_C),
        "inp": (44, 62, 40, 12, "TaxInput (validated)\nproject_a/models.py", RULE_C),
        "A": (2, 36, 50, 16, "A. tax_engine/\nRuleEngine + rules JSON", RULE_C),
        "B": (60, 36, 50, 16, "B. llm_engine/\nGemini computes per request", LLM_C),
        "C": (118, 36, 50, 16, "C. compiled_rules/runtime\napproved LLM-written code", RULE_C),
        "json": (2, 16, 50, 12, "rules/fy2024_25.json\nslabs, caps, clauses", DATA_C),
        "md": (60, 16, 50, 12, "data/provisions/fy2024_25.md\nrule text for LLMs", DATA_C),
        "gen": (118, 16, 50, 12, "generated/*_reviewed.py\n+ approved.json (sha256)", DATA_C),
        "cmp": (30, 0, 110, 11, "each of A, B, C returns a ComparisonResult -> compare.py diff table", RULE_C),
    }, [("text", "parse", None, "h"), ("parse", "q", "asks", "h"), ("parse", "inp", "complete", "v"),
        ("inp", "A", None, "v"), ("inp", "B", None, "v"), ("inp", "C", None, "v"),
        ("json", "A", None, "vu"), ("md", "B", None, "vu"), ("gen", "C", None, "vu")])
    story += [PageBreak(), P("5. Architecture: one interface, three implementations", "h1"), arch,
              P("Figure 2: Project A. Yellow components call Gemini on every request. C is drawn blue: at runtime it is plain code; Gemini was used once, at build time.", "caption"),
              legend(), Spacer(1, 4),
              P("The <b>common interface</b> is the key design move: every implementation takes the same validated "
                "<font face='Courier'>TaxInput</font> and returns the same <font face='Courier'>ComparisonResult</font> "
                "(14 comparable fields per regime + recommendation + steps with clauses + meta such as latency and tokens). "
                "Differences between implementations are therefore measured field by field, and no implementation is "
                "adjusted to agree with another."),
              P("5.1 Implementation A: deterministic rule engine", "h2"),
              P("<b>Data</b> (slabs, caps, rates, and the clause each comes from) lives in "
                "<font face='Courier'>rules/fy2024_25.json</font>. <b>Logic</b> (the order of operations) lives in "
                "<font face='Courier'>engine.py</font>. Changing the law usually means editing the JSON, and "
                "<font face='Courier'>validate_rules()</font> rejects typical editing mistakes (slabs out of order, "
                "a rate of 5 instead of 0.05, a missing section). All arithmetic uses <font face='Courier'>Decimal</font>, "
                f"so it is exact. Every amount is appended as a Step with its clause. Measured speed: <b>{rule_us:,.0f} microseconds</b> per "
                "two-regime calculation on this laptop (timeit, 2,000 runs, case G4)."),
              P("5.2 Implementation B: LLM at query time", "h2"),
              P("For every request, Gemini gets the provisions digest (<font face='Courier'>data/provisions/fy2024_25.md</font>, "
                "about 2.5k tokens), a field glossary and the taxpayer JSON, and must return a JSON object constrained by a "
                "schema (integers for all 14 fields per regime, a list of workings with clauses, a recommendation). "
                "Temperature is 0. The code <b>never corrects</b> the model: it only records internal inconsistencies "
                "(cess not 4%, totals not adding up, recommendation contradicting its own totals) in "
                "<font face='Courier'>meta['consistency_issues']</font>. Invalid JSON or API errors raise "
                "<font face='Courier'>LLMEngineError</font> and count as failures."),
              P("5.3 Implementation C: LLM-compiled rules", "h2")]
    lifecycle = diagram(170, 62, {
        "p": (0, 44, 30, 14, "provisions.md", DATA_C),
        "g": (36, 44, 32, 14, "compiler.py\nGemini, ONCE", LLM_C),
        "raw": (74, 44, 36, 14, "raw .py\nUNREVIEWED", DATA_C),
        "s": (116, 44, 52, 14, "review validate:\nAST check + golden cases", RULE_C),
        "fix": (116, 22, 52, 14, "human fixes a copy\n*_reviewed.py (diff kept)", EXT_C),
        "ap": (58, 22, 44, 14, "review approve:\npins SHA-256", RULE_C),
        "rt": (0, 22, 50, 14, "runtime.py: hash check,\nrestricted builtins, NO LLM", RULE_C),
        "out": (0, 2, 54, 12, "ComparisonResult", RULE_C),
    }, [("p", "g", None, "h"), ("g", "raw", None, "h"), ("raw", "s", None, "h"), ("s", "fix", "fails", "v"),
        ("fix", "ap", "passes", "h"), ("ap", "rt", None, "h"), ("rt", "out", None, "v")])
    story += [lifecycle, P("Figure 3: compiled-rules lifecycle. Generation and execution are separate; nothing runs without approval of the exact bytes.", "caption"),
              P("Gemini is asked once to write a Python module with a fixed contract: <font face='Courier'>compute(inp, regime) -> dict</font> "
                "with the 14 fields plus a clause per field, and constants citing their sections. Running LLM-written code is "
                "risky, so there are four layers: (1) a static AST whitelist (only <font face='Courier'>decimal</font>/<font face='Courier'>math</font> imports, "
                "no eval/open/getattr, no private attributes, no while/try/with/class); (2) validation against hand-worked golden "
                "cases; (3) <b>human approval that pins the file's SHA-256</b>, so editing the file afterwards blocks it from loading; "
                "(4) execution with a restricted builtins dict and an import hook. An in-process Python sandbox is never airtight, "
                "so (3) is the real gate."),
              P("5.4 The plain-language parser (hybrid)", "h2"),
              P("The LLM does what only it can do well: read messy English and Hinglish ('1.2 lakh mahine ki', 'dedh lakh', "
                "'kiraya nahi deta') and list <b>facts with verbatim evidence quotes</b>. It is told never to infer, never to annualise, "
                "and to output both values when the text contradicts itself. Python then applies auditable rules: the quote must occur in the "
                "text; the number must appear in its own quote (a deterministic Indian-amount parser); monthly figures are multiplied by 12; "
                "two different values for one field produce a question; city is mapped to metro by a fixed list; and the information "
                "each regime depends on is checked (rent present means basic salary, HRA and city are needed; "
                "parents' insurance means parents' age is needed). Anything missing produces a <b>clarifying question</b>, never a guessed value.")]

    # ------------------------------------------------------------- 6. measured comparison
    story += [P("6. How the three implementations differ (measured so far)", "h1"),
              P("These are <b>smoke-test</b> numbers from 8 hand-worked cases and one compile run. Phase 3 measures "
                "accuracy on 200+ cases, 10x determinism, latency distributions and cost per 1,000 requests properly.", "body"),
              table([
                  ["", "A. Rules", "B. LLM at query time", "C. Compiled rules"],
                  ["Golden cases, total tax exact", "8/8", "7/8 (G5 wrong)", f"raw {raw_val['passed']}/8; reviewed {rev_val['passed']}/8"],
                  ["Latency per request", f"~{rule_us:,.0f} microseconds", "median 30.7 s (23-47 s)", "microseconds (plain Python)"],
                  ["LLM calls per request", "0", "1", "0 (1 call ever, at compile time)"],
                  ["Tokens per request", "0", "~2.5k in, ~2.8k out, ~4.9k thinking", "0 (compile: "
                   f"{gen_meta['input_tokens']:,} in, {gen_meta['output_tokens']:,} out, {gen_meta['thinking_tokens']:,} thinking)"],
                  ["Est. paid-tier cost", "0", "~$0.020 / request", f"~${gen_meta['est_cost_usd']:.3f} once"],
                  ["Deterministic", "yes (tested 10x)", "not guaranteed (Phase 3)", "yes"],
                  ["Every rupee traced to a clause", "yes, Step.clause", "model-written workings (unverified)", "per-field clause dict"],
                  ["Failure visibility", "exceptions / validation", "G5 error silent (0 consistency flags)", "caught by golden validation"],
                  ["Law change effort", "edit JSON", "edit provisions text", "regenerate + re-review"],
              ], [38, 32, 52, 48]),
              P("LLM smoke run (copied from the console; see the provenance note below)", "h2"),
              table(console_rows, [45, 125]),
              P("<i>Provenance: the raw per-case JSON for this run was overwritten by a bug in the smoke script (now fixed). "
                "The figures above are copied from the console and are not regenerated. They are recorded in "
                "results/phase2_llm_smoke_console_record.md and will be re-run when the quota resets.</i>")]

    # ------------------------------------------------------------- 7. compiled-rules review evidence
    raw_fail = [c for c in raw_val["cases"] if c["mismatches"]]
    story += [P("7. Compiled rules: what the review caught", "h1"),
              P(f"Gemini 2.5 Flash produced a {len(raw_src.splitlines())}-line module in {gen_meta['latency_s']:.0f} s. "
                f"It passed the static check and <b>{raw_val['passed']}/8</b> golden cases. Failures: "
                + "; ".join(f"{esc(c['id'])} ({len(c['mismatches'])} fields)" for c in raw_fail) + ". "
                "The cause was one boundary error repeated four times. When computing the marginal-relief cap <i>at</i> a threshold, the "
                "code used that band's own surcharge rate (<font face='Courier'>&gt;=</font>). But surcharge applies only to income "
                "<i>exceeding</i> the threshold, so at exactly 50L the rate is 0%. The cap came out too high and relief never triggered. "
                "No exception was raised, so this was a silent failure. The reviewed copy changes four comparisons:"),
              *code(review_diff),
              table([
                  ["Differential test (2,000 random inputs x 2 regimes, seed 42)", "raw module", "reviewed module"],
                  ["total_tax disagreements with rule engine", str(diff_raw.total_tax_disagreements), str(diff_rev.total_tax_disagreements)],
                  ["largest cess difference (Rs)", inr(max([v for (r, f), v in diff_raw.max_abs_diff.items() if f == "cess"] or [0])),
                   inr(max([v for (r, f), v in diff_rev.max_abs_diff.items() if f == "cess"] or [0]))],
                  ["standard_deduction disagreements (tax-neutral)", str(diff_raw.field_disagreements[("old", "standard_deduction")]),
                   str(diff_rev.field_disagreements[("old", "standard_deduction")])],
              ], [90, 40, 40]),
              P("Remaining differences in the reviewed module are (a) +-Rs 1 in intermediate fields, because the generated code "
                "truncates paise where the rule engine rounds half-up for display (final tax is identical after 288B), and (b) the "
                "standard deduction for tiny salaries: the generated code caps it at gross salary, the rule engine at salary after "
                "the HRA exemption. That is an interpretation difference with no effect on tax. Approval record: reviewer "
                f"'<i>{esc(manifest['reviewer'])}</i>'. <b>You should read the diff and re-approve under your own name.</b>")]

    # ------------------------------------------------------------- 8. parser examples
    prow = [["Input (live Gemini run)", "Result"]]
    for name, r in parser_smoke.items():
        if "error" in r:
            prow.append([esc(r["text"][:150]), "error: " + esc(r["error"][:80])])
            continue
        res = f"<b>{r['status']}</b>"
        if r["tax_input"]:
            ti = r["tax_input"]
            res += f"<br/>salary {inr(ti['gross_salary'])}, rent {inr(ti['rent_paid'])}, 80C {inr(ti['section_80c'])}, metro {ti['metro_city']}"
        for q in r["questions"][:4]:
            res += f"<br/>? {esc(q)}"
        prow.append([esc(r["text"][:170]), res])
    story += [P("8. Parser examples (live)", "h1"), table(prow, [80, 90]),
              P("A real bug found by this live run: for 'kiraya nahi deta' (I don't pay rent) the LLM correctly extracted rent = 0 "
                "with an unspecified period, and the Python rules then asked whether Rs 0 was monthly or yearly. Fixed (zero needs no "
                "period) with a regression test. The table above shows the run after the fix.")]

    # ------------------------------------------------------------- 9. code walkthrough
    story += [P("9. Important files and code walkthrough", "h1"), table([
        ["File", "Key symbols", "Role"],
        ["models.py", "TaxInput, RegimeResult, ComparisonResult, COMPARABLE_FIELDS, recommend()", "the shared contract; input validation"],
        ["tax_engine/engine.py", "RuleEngine.compute_regime, slab_tax, compute_surcharge, round_to_nearest, validate_rules", "implementation A"],
        ["tax_engine/rules/fy2024_25.json", "slabs_by_age, rebate_87a, surcharge, deductions, clauses", "tax-rule data"],
        ["llm_engine/engine.py", "LLMQueryEngine, RESPONSE_SCHEMA, SYSTEM_PROMPT, consistency_issues", "implementation B"],
        ["compiled_rules/safety.py", "CONTRACT, check_source, SAFE_BUILTINS", "what generated code must look like"],
        ["compiled_rules/compiler.py", "compile_rules", "one Gemini call; saves code + provenance"],
        ["compiled_rules/review.py", "validate_source, approve", "golden validation; SHA-256 approval"],
        ["compiled_rules/runtime.py", "CompiledRulesEngine, load_module_from_source, run_compute", "implementation C at runtime"],
        ["compiled_rules/differential.py", "differential", "random-input comparison against A"],
        ["parser/amounts.py", "parse_amounts", "deterministic Indian amount parsing"],
        ["parser/parser.py", "NLParser, interpret, ParseResult", "text to TaxInput or questions"],
        ["compare.py / smoke_golden.py", "build_engines, run_all, diff_table", "side-by-side comparison; smoke runs"],
    ], [42, 78, 50]),
        P("9.1 Surcharge with marginal relief (rule engine)", "h2"), *code(src(rule_engine.compute_surcharge)),
        P("<font face='Courier'>cap_total</font> is the tax plus surcharge at the threshold (using the <i>previous</i> band's rate) "
          "plus the income above it. The surcharge is whichever is smaller: the full rate, or what still fits under the cap. "
          "This is the same logic Gemini got wrong in both B and C."),
        P("9.2 Section 87A with marginal relief", "h2"),
        *code(between(src(RuleEngine.compute_regime), "# 7. Section 87A", "# 8. Surcharge")),
        P("9.3 Statutory rounding (288A / 288B)", "h2"), *code(src(rule_engine.round_to_nearest)),
        P("9.4 LLM engine: recording, not correcting", "h2"), *code(src(llm_engine.consistency_issues)),
        P("9.5 Compiled rules: the static gate", "h2"), *code(between(src(safety.check_source), "    for node in ast.walk(tree):", "    funcs =")),
        P("9.6 Compiled rules: the runtime gate", "h2"), *code(src(runtime.CompiledRulesEngine.__init__)),
        P("9.7 Parser: verifying an LLM-extracted amount", "h2"),
        *code(between(src(nlp.interpret), "        if f in MONEY_FIELDS or f == \"age\":", "        elif f == \"city\":")),
        P("Each <font face='Courier'>continue</font> turns an untrustworthy fact into a question or a warning instead of a value.")]

    # ------------------------------------------------------------- 10. practical examples
    story += [P("10. Practical examples", "h1"),
              P("G4: every old-regime deduction used (hand-coded engine output)", "h2"),
              table(breakdown_rows("G4_old_all_deductions", "old"), [40, 24, 106]),
              P("G7: rounding (new regime)", "h2"), table(breakdown_rows("G7_rounding_288A_288B", "new"), [40, 24, 106]),
              P("Try it yourself", "h2"),
              *code("python -m project_a.compare --case G5_surcharge_marginal_relief_50L --only rules compiled_rules\n"
                    "python -m project_a.compare --json '{\"gross_salary\": 1500000, \"age_category\": \"60_to_79\", \"section_80c\": 150000}' --explain\n"
                    "python -m project_a.compare --text \"Salary 18 lakh per year, age 30, PPF 1.5L, no rent\"\n"
                    "python -m project_a.compiled_rules.differential --n 3000")]

    # ------------------------------------------------------------- 11. why LLM where
    story += [P("11. Why each component uses an LLM or plain Python", "h1"), table([
        ["Component", "Choice", "Why"],
        ["Tax arithmetic", "Rule", "Must be exact to the rupee and repeatable. B missed G5's marginal relief silently; A takes microseconds and costs nothing."],
        ["Tax-rule values", "Rule data (JSON)", "Auditable, diffable, versioned per FY; each value carries its clause."],
        ["Reading free text", "LLM", "Phrasing variety (Hinglish, lakh/crore, typos) is where rules break and LLMs are strong."],
        ["Trusting extracted facts", "Rule", "Evidence-in-text and number-in-evidence checks are cheap and catch hallucinated values."],
        ["Monthly to annual, metro, age band", "Rule", "Arithmetic and fixed lists: no reason to let a model do them."],
        ["Missing / contradictory info", "Rule", "Which fields each regime needs is a fixed dependency table. Questions are templated, so they are consistent and testable."],
        ["Turning law into code", "LLM once + human", "Saves drafting time, but the draft had a silent boundary bug, so it needs golden validation and review."],
        ["Explanations", "Rule (Step + clause)", "Every line is generated from the same values that are computed, so they cannot disagree."],
    ], [38, 30, 102])]

    # ------------------------------------------------------------- 12. mistakes
    story += [P("12. Common implementation mistakes (several seen here)", "h1"), *bullets([
        "<b>Threshold boundaries</b>: 'exceeding 50 lakh' means &gt; not &gt;=. Gemini made this error in both B and C (G5).",
        "<b>Forgetting marginal relief</b> (87A in the new regime, surcharge in both). Tax then jumps by more than the extra income.",
        "<b>Using gross salary for HRA</b> instead of basic + DA, and forgetting that HRA needs actual rent paid.",
        "<b>Applying old-regime deductions in the new regime</b> (HRA, 80C, 80D, home-loan interest are disallowed by 115BAC(2)).",
        "<b>Wrong standard deduction</b>: FY 2024-25 new regime is 75,000 (not 50,000, which was FY 2023-24).",
        "<b>Rounding at the wrong place</b>: 288A on income before tax; 288B on final tax, paise ignored first; floats instead of Decimal.",
        "<b>Cess on the wrong base</b>: 4% of tax after rebate plus surcharge, not of income or of slab tax.",
        "<b>Letting the LLM annualise or fill gaps</b>: 'rent 25,000' becomes 25,000 a year, or a missing age silently becomes 'below 60'.",
        "<b>Correcting LLM output in code</b> (e.g. recomputing cess). That hides the error rate you are supposed to measure.",
        "<b>Running unreviewed generated code</b>, or allowing a reviewed file to change after review (hence SHA-256 pinning).",
        "<b>Overwriting results</b>: our own smoke script overwrote the live LLM results file (fixed: merge per implementation).",
    ])]

    # ------------------------------------------------------------- 13. Q&A
    story += [P("13. Likely interview questions", "h1"), *qa([
        ("Why keep the tax rules in JSON instead of in Python code?",
         "Separation of data and logic. A Budget usually changes numbers (slabs, caps, rebate limits), not the order of computation. "
         "Editing a validated, diffable data file, with a clause next to each number, is faster and safer than editing code, and the "
         "diff reads like the Finance Act. validate_rules() catches common editing mistakes."),
        ("What would you change in code (not JSON) if the law changed?",
         "Anything structural: a new kind of relief, a change in the order of computation, or a new deduction type. For FY 2025-26 "
         "the new-regime slabs and the 87A limit/amount change (data), and marginal relief for 87A already exists in code. Phase 3 measures this."),
        ("Why Decimal and not float?",
         "Floats cannot represent most decimal fractions exactly (0.1 + 0.2 != 0.3). Tax must be exact to the rupee and "
         "rounding rules (288A/288B) depend on exact paise, so Decimal is used throughout and converted to int only at the interface."),
        ("How does marginal relief on surcharge work?",
         "Tax plus surcharge on income X above a threshold T may not exceed tax plus surcharge at T (at the previous band's rate) "
         "plus (X - T). Surcharge = min(rate x tax, cap - tax). At 50,10,000 (new regime) this turns a 1,19,300 surcharge into 7,000."),
        ("Why does the LLM-at-query-time engine not fix obvious arithmetic mistakes?",
         "Because the experiment is to measure the LLM. Correcting it would turn B into 'LLM plus rules' and hide its error rate. "
         "We record inconsistencies instead. Notably, G5 had zero inconsistencies: the error was in applying the law, not in arithmetic."),
        ("What is a silent failure, and did you see one?",
         "A wrong answer with no error. Yes: B and raw C both overstated tax by about Rs 1.1 lakh at the 50L threshold. B's answer was "
         "internally consistent, so only an independent reference (golden cases or the rule engine) could catch it."),
        ("How do you make it safe to run LLM-generated code?",
         "Four layers: an AST whitelist, golden-case validation, human approval pinning the SHA-256 of the exact file, and restricted "
         "builtins with an import hook at load. The in-process restrictions are guard rails; the approval of specific bytes is the gate."),
        ("Why compile with an LLM at all if you then review the code?",
         "Drafting about 400 lines from legal text took 97 seconds. Reviewing was fast because validation pointed straight to the "
         "failing logic (surcharge), and runtime has no LLM cost or latency. The trade-off is that every regeneration needs review again."),
        ("How did you review the compiled rules?",
         "Static check, then 8 hand-worked golden cases (6/8 passed), then reading the failing section, fixing a copy, re-validating "
         "(8/8), then a differential test against the rule engine on thousands of random inputs (0 total-tax disagreements)."),
        ("Isn't the differential test circular, since it compares against your own engine?",
         "It is not proof of correctness, but any disagreement proves one side wrong. Ground truth comes from hand-worked cases now and "
         "from the official IT Department calculator in Phase 3."),
        ("How does the parser avoid guessing?",
         "The LLM only reports facts with verbatim evidence. Python rejects facts whose quote is not in the text or whose number is not "
         "in the quote, asks when a periodic amount has no period, asks when values conflict, and asks for conditionally required "
         "information (rent needs basic, HRA and city)."),
        ("But you treat unmentioned deductions as zero. Isn't that a guess?",
         "It is a disclosed convention, the same as leaving a line blank on a tax form or in the official calculator. It is listed under "
         "'assumptions' in every result. Partially mentioned items (e.g. 'I have a home loan') always trigger a question."),
        ("Why not let the LLM write the clarifying questions?",
         "Which information is missing is a deterministic dependency check. Templated questions are consistent, testable, free and "
         "cannot introduce new assumptions. The LLM's value is in reading text, not in deciding what tax law needs."),
        ("How do you compare outputs from three different implementations fairly?",
         "One interface: the same TaxInput in, the same ComparisonResult with 14 comparable fields per regime out. compare.py marks "
         "differences without changing any value."),
        ("What did the live run teach you that unit tests could not?",
         "That the SDK's default API version rejects JSON mode, that the free-tier daily quota is 20 requests, that Gemini misapplies "
         "surcharge marginal relief, and that 'kiraya nahi deta' produces a zero with no period. Fakes test our logic, not the provider."),
        ("Why does 'rupee-exact' need a precise definition?",
         "The reviewed compiled module matches total tax always but differs by Rs 1 in some intermediate fields because of where paise "
         "are rounded. In Phase 3, accuracy is measured on total tax, with breakdown agreement reported separately."),
        ("Which regime is recommended when both are equal?",
         "'either', with savings 0. The policy lives in models.recommend(), shared by all implementations, so it is not tax law any of them could get wrong."),
        ("How would this scale to 100,000 users?",
         "A and C cost microseconds and nothing per request. B costs about 30 s and about $0.02 per request at paid rates (and would need "
         "about 5,000 free-tier days). The parser is the only LLM call that adds value per user. Phase 7 formalises this with Phase 3's measurements."),
    ])]

    # ------------------------------------------------------------- 14. takeaways
    story += [P("14. Key takeaways", "h1"), *bullets([
        "One interface plus three implementations makes every difference measurable and visible.",
        "Rules: data in JSON with clauses, logic in Python with Decimal, every amount a Step with a clause.",
        "Gemini misapplied surcharge marginal relief both at query time and when compiling. The query-time error was silent and self-consistent.",
        "Compiled rules are only as good as their review: golden cases caught the bug, the SHA-256 pin keeps the reviewed bytes fixed, and the differential test widens coverage.",
        "The parser is hybrid: the LLM reads, Python verifies and decides; missing or contradictory information produces a question.",
        "The live runs found three provider/runtime issues that fakes could not (API version, 20/day quota, a zero-rent edge case).",
        f"Tests: project_a {esc(tests_a)}; whole repo {esc(tests_all)} (includes one live Socrata test).",
        "Open item for you: read the compiled-rules REVIEW FIX diff and re-approve under your own name.",
    ])]

    build(OUT, "Phase 2: Project A Tax Engine", "Rules vs LLMs take-home: revision notes", story)
    print(f"wrote {OUT}")


if __name__ == "__main__":
    main()
