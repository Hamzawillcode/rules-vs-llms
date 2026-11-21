"""Step 2 of implementation C: validate and approve a generated rule module.

    python -m project_a.compiled_rules.review validate <file.py>
    python -m project_a.compiled_rules.review approve  <file.py> --reviewer "Your Name" --notes "what you checked"

`validate` = static safety check + run every golden case (hand-worked expected values).
`approve` refuses unless validate passes, then pins the file's SHA-256 in approved.json.
If the generated code is wrong, copy it to <name>_reviewed.py, fix the copy, validate and
approve the copy. The raw file is kept so the diff (what the human had to fix) is auditable.
"""
from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from project_a.compiled_rules.compiler import sha256_text
from project_a.compiled_rules.runtime import (
    APPROVED_MANIFEST, CompiledRulesError, load_module_from_source, read_manifest, run_compute,
)
from project_a.compiled_rules.safety import check_source
from project_a.models import TaxInput

DATA = Path(__file__).resolve().parent.parent / "data"
GOLDEN_FILES = {"2024-25": DATA / "golden_cases.json", "2025-26": DATA / "golden_cases_fy2025_26.json"}


def load_golden(fy: str = "2024-25") -> list[dict[str, Any]]:
    return json.loads(GOLDEN_FILES[fy].read_text())["cases"]


def validate_source(source: str, cases: list[dict[str, Any]] | None = None, fy: str = "2024-25") -> dict[str, Any]:
    cases = cases if cases is not None else load_golden(fy)
    report = check_source(source)
    result: dict[str, Any] = {"static_ok": report.ok, "static_problems": report.problems,
                              "cases": [], "passed": 0, "failed": 0, "errors": 0}
    if not report.ok:
        return {**result, "ok": False}
    try:
        module = load_module_from_source(source)
    except Exception as exc:  # noqa: BLE001 — any load failure is a validation failure
        return {**result, "ok": False, "load_error": f"{type(exc).__name__}: {exc}"}

    for case in cases:
        inp = TaxInput.from_dict(case["input"])
        entry: dict[str, Any] = {"id": case["id"], "mismatches": []}
        try:
            for regime, expected in case["expected"].items():
                got = run_compute(module.compute, inp, regime).comparable()
                entry["mismatches"] += [{"regime": regime, "field": f, "expected": v, "got": got[f]}
                                        for f, v in expected.items() if got[f] != v]
            result["passed" if not entry["mismatches"] else "failed"] += 1
        except Exception as exc:  # noqa: BLE001 — generated code may raise anything
            entry["error"] = f"{type(exc).__name__}: {exc}"
            result["errors"] += 1
        result["cases"].append(entry)
    result["ok"] = result["failed"] == 0 and result["errors"] == 0
    return result


def approve(path: Path, reviewer: str, notes: str, manifest_path: Path = APPROVED_MANIFEST,
            fy: str | None = None) -> dict[str, Any]:
    source = path.read_text()
    fy = fy or load_module_from_source(source).RULES_METADATA.get("financial_year", "2024-25")
    validation = validate_source(source, fy=fy)
    if not validation["ok"]:
        raise CompiledRulesError(f"refusing to approve {path.name}: validation failed "
                                 f"({validation['failed']} failed, {validation['errors']} errors, "
                                 f"static problems {validation['static_problems']})")
    manifest = read_manifest(manifest_path)
    manifest[fy] = {
        "file": path.name, "sha256": sha256_text(source), "reviewer": reviewer, "notes": notes,
        "approved_at_utc": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        "golden_cases_passed": validation["passed"],
    }
    manifest_path.write_text(json.dumps(manifest, indent=2))
    return manifest[fy]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate")
    v.add_argument("file", type=Path)
    v.add_argument("--fy", default="2024-25")
    a = sub.add_parser("approve")
    a.add_argument("file", type=Path)
    a.add_argument("--reviewer", required=True)
    a.add_argument("--notes", required=True)
    a.add_argument("--fy", default=None)
    args = p.parse_args(argv)

    if args.cmd == "validate":
        res = validate_source(args.file.read_text(), fy=args.fy)
        args.file.with_suffix(".validation.json").write_text(json.dumps(res, indent=2))
        print(f"static check: {'OK' if res['static_ok'] else res['static_problems']}")
        if "load_error" in res:
            print(f"load error: {res['load_error']}")
        for c in res["cases"]:
            status = "PASS" if not c["mismatches"] and "error" not in c else "FAIL"
            print(f"  {status} {c['id']}" + (f"  error={c['error']}" if "error" in c else ""))
            for m in c["mismatches"]:
                print(f"       {m['regime']}.{m['field']}: expected {m['expected']:,} got {m['got']:,}")
        print(f"passed {res['passed']} failed {res['failed']} errors {res['errors']} -> {'OK' if res['ok'] else 'NOT OK'}")
        return 0 if res["ok"] else 1
    try:
        entry = approve(args.file, args.reviewer, args.notes, fy=args.fy)
    except CompiledRulesError as exc:
        print(exc)
        return 1
    print(f"approved: {json.dumps(entry, indent=2)}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
