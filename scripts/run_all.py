"""Single entry point that reproduces every reported number.

    python -m scripts.run_all              # replay recorded LLM responses: no API calls, no quota
    python -m scripts.run_all --live       # call Gemini for anything not cached (budget-capped)
    python -m scripts.run_all --with-data  # also (re)download + verify the NYC 311 snapshot first

Steps run in order and stop at the first failure, so no stale number is reported.
LLM_MODE=replay makes every LLM step read results/llm_cache/ (see shared/llm_cache.py).
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time

from shared.config import REPO_ROOT

PY = sys.executable

# (name, command, needs) — needs: "" always, "data" only with --with-data
STEPS: list[tuple[str, list[str], str]] = [
    ("NYC 311 download + verify", [PY, "-m", "scripts.download_nyc311"], "data"),
    ("unit + suite tests (offline)", [PY, "-m", "pytest", "-m", "not network", "-q"], ""),
    ("A: generate 200+ case suites (oracle)", [PY, "-m", "project_a.testsuite.generate_cases"], ""),
    ("A: measure rules + compiled rules", [PY, "-m", "project_a.evaluate", "--part", "rules", "compiled"], ""),
    ("A: measure LLM at query time + parser", [PY, "-m", "project_a.evaluate", "--part", "llm", "parser"], ""),
    ("A: official calculator sheet status", [PY, "-m", "project_a.testsuite.official_check", "compare"], "optional"),
    ("B: profile raw 2023 data", [PY, "-m", "project_b.profiling.profile"], ""),
    ("B: execute the EDA notebook (same checks, with evidence)", [PY, "-m", "scripts.run_notebook"], ""),
    ("B: evaluate rule / stats / LLM detectors", [PY, "-m", "project_b.evaluate"], ""),
    ("B: hybrid pipeline end to end", [PY, "-m", "project_b.hybrid.pipeline"], ""),
    ("render RESULTS_A / RESULTS_B / DECISION_MATRIX", [PY, "-m", "scripts.build_reports"], ""),
]


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--live", action="store_true", help="allow live Gemini calls for uncached requests")
    p.add_argument("--with-data", action="store_true")
    args = p.parse_args(argv)
    env = {**os.environ, "LLM_MODE": "cached" if args.live else "replay"}
    print(f"LLM_MODE={env['LLM_MODE']}")
    for name, cmd, needs in STEPS:
        if needs == "data" and not args.with_data:
            print(f"-- skip  {name} (needs --with-data)")
            continue
        print(f"== run   {name}", flush=True)
        t0 = time.perf_counter()
        rc = subprocess.call(cmd, cwd=REPO_ROOT, env=env)
        print(f"   {name}: exit {rc} in {time.perf_counter() - t0:.1f}s", flush=True)
        if rc != 0 and needs != "optional":
            print(f"!! stopped: '{name}' failed")
            return rc
    print("all steps passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
