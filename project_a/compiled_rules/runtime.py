"""Step 3 of implementation C: run an APPROVED compiled rule module. No LLM involved.

The loader refuses to run code unless:
  * approved.json names the file for this FY, and
  * the file's SHA-256 still equals the hash recorded at approval (tamper / drift check), and
  * the static safety check still passes.
The module is executed with a restricted builtins dict and an import hook that only
allows `decimal` and `math`.
"""
from __future__ import annotations

import builtins
import json
import logging
from pathlib import Path
from types import ModuleType
from typing import Any, Callable

from project_a.compiled_rules.compiler import GENERATED_DIR, sha256_text
from project_a.compiled_rules.safety import ALLOWED_IMPORTS, SAFE_BUILTINS, check_source
from project_a.models import COMPARABLE_FIELDS, ComparisonResult, RegimeResult, Step, TaxInput, recommend

log = logging.getLogger(__name__)
APPROVED_MANIFEST = Path(__file__).parent / "approved.json"


class CompiledRulesError(RuntimeError):
    pass


def _restricted_import(name, globals=None, locals=None, fromlist=(), level=0):
    if name.split(".")[0] not in ALLOWED_IMPORTS or level:
        raise ImportError(f"import of '{name}' is blocked in compiled rules")
    return builtins.__import__(name, globals, locals, fromlist, level)


def load_module_from_source(source: str, name: str = "compiled_rules_module") -> ModuleType:
    """Exec already-checked source in a fresh module with restricted builtins."""
    report = check_source(source)
    if not report.ok:
        raise CompiledRulesError(f"static check failed: {report.problems}")
    module = ModuleType(name)
    module.__dict__["__builtins__"] = {**SAFE_BUILTINS, "__import__": _restricted_import}
    exec(compile(source, name, "exec"), module.__dict__)  # noqa: S102 — gated by check + approval
    if not callable(module.__dict__.get("compute")):
        raise CompiledRulesError("module has no compute()")
    return module


def run_compute(compute: Callable[[dict, str], dict], inp: TaxInput, regime: str) -> RegimeResult:
    """Call the module and enforce the output contract (types only — values are never adjusted)."""
    out = compute(inp.to_dict(), regime)
    if not isinstance(out, dict):
        raise CompiledRulesError(f"compute returned {type(out).__name__}, expected dict")
    missing = [f for f in COMPARABLE_FIELDS if f not in out]
    if missing:
        raise CompiledRulesError(f"compute output missing fields: {missing}")
    bad = [f for f in COMPARABLE_FIELDS if isinstance(out[f], bool) or not isinstance(out[f], int)]
    if bad:
        raise CompiledRulesError(f"non-integer output fields: {bad}")
    res = RegimeResult(regime=regime, **{f: out[f] for f in COMPARABLE_FIELDS})
    clauses = out.get("clauses", {}) if isinstance(out.get("clauses"), dict) else {}
    res.steps = [Step(f, f, out[f], str(clauses.get(f, ""))) for f in COMPARABLE_FIELDS]
    return res


def read_manifest(path: Path = APPROVED_MANIFEST) -> dict[str, Any]:
    return json.loads(path.read_text()) if path.exists() else {}


class CompiledRulesEngine:
    name = "compiled_rules"

    def __init__(self, fy: str = "2024-25", manifest_path: Path = APPROVED_MANIFEST, rules_dir: Path = GENERATED_DIR):
        entry = read_manifest(manifest_path).get(fy)
        if not entry:
            raise CompiledRulesError(f"no approved compiled rules for FY {fy}. Run the compiler, then "
                                     "`python -m project_a.compiled_rules.review approve <file>`.")
        path = rules_dir / entry["file"]
        source = path.read_text()
        if sha256_text(source) != entry["sha256"]:
            raise CompiledRulesError(f"{path.name} changed since it was approved (hash mismatch) — re-review it")
        self.fy, self.entry = fy, entry
        self.module = load_module_from_source(source, name=path.stem)
        log.info("loaded approved compiled rules %s (reviewer %s)", path.name, entry.get("reviewer"))

    def calculate(self, inp: TaxInput) -> ComparisonResult:
        compute = self.module.compute
        old = run_compute(compute, inp, "old")
        new = run_compute(compute, inp, "new")
        rec, savings = recommend(old.total_tax, new.total_tax)
        expl = "Both regimes equal." if rec == "either" else f"The {rec} regime is cheaper by Rs {savings:,}."
        return ComparisonResult(self.name, old, new, rec, savings, expl,
                                meta={"fy": self.fy, "rules_file": self.entry["file"], "sha256": self.entry["sha256"],
                                      "reviewer": self.entry.get("reviewer")})
