"""The contract a compiled rule module must satisfy, and a static safety check.

Defence in depth for running LLM-written code:
  1. static AST whitelist (this file)       - rejects obviously dangerous constructs
  2. golden-case validation (review.py)     - rejects wrong tax logic
  3. human approval pinned by SHA-256       - nothing runs unless a person signed off on THESE bytes
  4. restricted builtins at load (runtime)  - limits what approved code can reach

An in-process Python sandbox is never airtight, so (1) and (4) are guard rails;
(3) is the real gate.
"""
from __future__ import annotations

import ast
import builtins
from dataclasses import dataclass, field

ALLOWED_IMPORTS = {"decimal", "math"}
FORBIDDEN_NAMES = {
    "eval", "exec", "compile", "open", "__import__", "globals", "locals", "vars", "getattr", "setattr",
    "delattr", "input", "breakpoint", "exit", "quit", "help", "memoryview", "type", "object", "super",
    "classmethod", "staticmethod", "property", "__builtins__", "os", "sys", "subprocess", "importlib",
}
FORBIDDEN_NODES = (ast.While, ast.Global, ast.Nonlocal, ast.AsyncFunctionDef, ast.Await, ast.ClassDef,
                   ast.Try, ast.With, ast.AsyncWith, ast.Yield, ast.YieldFrom)
MAX_LINES = 500

SAFE_BUILTINS = {
    name: getattr(builtins, name)
    for name in ("abs", "min", "max", "round", "int", "float", "str", "bool", "len", "range", "sum", "sorted",
                 "dict", "list", "tuple", "enumerate", "zip", "isinstance", "any", "all", "reversed",
                 "ValueError", "KeyError", "TypeError", "ArithmeticError")
}

CONTRACT = """Write ONE self-contained Python module that implements the provisions as executable rules.

Required interface:
    RULES_METADATA = {"financial_year": "<e.g. 2024-25>", "sources": ["<section / act references>"]}

    def compute(inp: dict, regime: str) -> dict:
        '''inp keys (annual rupees unless noted): gross_salary:int, age_category:str ('below_60'|'60_to_79'|'80_plus'),
        basic_salary:int, hra_received:int, rent_paid:int, metro_city:bool, section_80c:int, section_80ccd_1b:int,
        health_insurance_self:int, health_insurance_parents:int, parents_senior_citizen:bool, home_loan_interest:int.
        regime is 'old' or 'new'.'''
        # must return a dict with these integer keys (whole rupees):
        # hra_exemption, standard_deduction, house_property_loss, gross_total_income, deduction_80c,
        # deduction_80ccd_1b, deduction_80d, total_deductions, taxable_income, tax_on_slabs, rebate_87a,
        # surcharge, cess, total_tax
        # plus "clauses": a dict mapping each of those keys to the section/rule it comes from.

Constraints (the module is statically checked and rejected otherwise):
- Only `import math` and `from decimal import ...` are allowed. No other imports, no I/O, no classes.
- No while loops, try/except, with-blocks, global/nonlocal or classes; no attribute names starting with "_".
- Do not call eval/exec/open/getattr/type/__import__.
- Put every rate, limit and slab in clearly named module-level constants, each with a comment citing its section.
- Use Decimal for arithmetic and return Python ints."""


@dataclass
class SafetyReport:
    ok: bool
    problems: list[str] = field(default_factory=list)


def check_source(source: str) -> SafetyReport:
    problems: list[str] = []
    if len(source.splitlines()) > MAX_LINES:
        problems.append(f"module longer than {MAX_LINES} lines")
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return SafetyReport(False, [f"syntax error: {exc}"])

    for node in ast.walk(tree):
        if isinstance(node, FORBIDDEN_NODES):
            problems.append(f"line {getattr(node, 'lineno', '?')}: {type(node).__name__} not allowed")
        elif isinstance(node, ast.Import):
            for a in node.names:
                if a.name.split(".")[0] not in ALLOWED_IMPORTS:
                    problems.append(f"line {node.lineno}: import {a.name} not allowed")
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".")[0] not in ALLOWED_IMPORTS or node.level:
                problems.append(f"line {node.lineno}: from {node.module} import not allowed")
        elif isinstance(node, ast.Name) and node.id in FORBIDDEN_NAMES:
            problems.append(f"line {node.lineno}: name '{node.id}' not allowed")
        elif isinstance(node, ast.Attribute) and node.attr.startswith("_"):
            problems.append(f"line {node.lineno}: private/dunder attribute '.{node.attr}' not allowed")

    funcs = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    if "compute" not in funcs:
        problems.append("missing top-level function compute(inp, regime)")
    elif [a.arg for a in funcs["compute"].args.args] != ["inp", "regime"]:
        problems.append("compute must have exactly the parameters (inp, regime)")
    if not any(isinstance(n, ast.Assign) and any(getattr(t, "id", None) == "RULES_METADATA" for t in n.targets)
               for n in tree.body):
        problems.append("missing RULES_METADATA")
    return SafetyReport(not problems, problems)
