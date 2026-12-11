"""Execute the Project B EDA notebook top to bottom, in place, so its outputs match the current code and data.

    python -m scripts.run_notebook                      # project_b/profiling/eda.ipynb
    python -m scripts.run_notebook path/to/other.ipynb

The kernel is this same Python (sys.executable), so the notebook sees the repo's installed packages whatever
kernels the machine has registered. Any cell error stops the run with a non-zero exit, so a broken notebook
is never reported as passing.
"""
from __future__ import annotations

import json
import os
import sys
import tempfile
import time
from pathlib import Path

import nbformat
from nbclient import NotebookClient

from shared.config import REPO_ROOT

DEFAULT = REPO_ROOT / "project_b" / "profiling" / "eda.ipynb"
KERNEL = "rules-vs-llms-run"


def run(path: Path) -> None:
    nb = nbformat.read(path, as_version=4)
    kernelspec = nb.metadata.get("kernelspec")
    with tempfile.TemporaryDirectory() as tmp:
        # a throw-away kernelspec pointing at this interpreter; JUPYTER_PATH is searched before user kernels
        spec = Path(tmp) / "kernels" / KERNEL
        spec.mkdir(parents=True)
        (spec / "kernel.json").write_text(json.dumps({
            "argv": [sys.executable, "-m", "ipykernel_launcher", "-f", "{connection_file}"],
            "display_name": "Python (repo)", "language": "python"}))
        os.environ["JUPYTER_PATH"] = os.pathsep.join(filter(None, [tmp, os.environ.get("JUPYTER_PATH")]))
        t0 = time.perf_counter()
        NotebookClient(nb, kernel_name=KERNEL, timeout=1800,
                       resources={"metadata": {"path": str(path.parent)}}).execute()
    if kernelspec:
        nb.metadata["kernelspec"] = kernelspec     # keep the notebook's own kernel choice for editors
    nbformat.write(nb, path)
    print(f"executed {path.relative_to(REPO_ROOT)}: {len(nb.cells)} cells in {time.perf_counter() - t0:.0f} s")


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    run(Path(args[0]).resolve() if args else DEFAULT)
    return 0


if __name__ == "__main__":
    sys.exit(main())
