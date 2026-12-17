"""Run a research notebook from top to bottom and keep its outputs: what `ql research <name>` does (2026-12-03).

    run(path, timeout=600, on_cell=None) -> Ran

The notebook runs on this environment's Python kernel (ipykernel), in its own folder, so a strategy's research.ipynb opens
the strategy's object store with a plain ResearchBook() (quantlab/engine/research_book.py), the one main.py reads in a backtest.
Its outputs are written back into the file, as "Run All" then "Save" in Jupyter would, so they can be read and committed.
A cell that raises stops the run: the cells before it keep their outputs, and Ran says which cell failed and why.
nbclient and ipykernel are dev dependencies (laptops only): this module imports them only when it runs.
"""
from __future__ import annotations

import subprocess
import time
import uuid
import warnings
from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class Ran:
    path: Path
    cells: int                                   # code cells run (the failed one included)
    total: int                                   # code cells in the notebook
    seconds: float
    error: str | None = None                     # "cell 4: KeyError: 'roic'" when a cell raised
    printed: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.error is None


class NotebookError(Exception):
    """The notebook can't be run at all (missing, not a notebook, no kernel): nothing was changed."""


def run(path: Path, timeout: int = 600, on_cell=None) -> Ran:
    """Run every code cell in order and save the outputs into the file. on_cell(index, total, cell) is called before each code cell
    and once more after it with the cell's printed text (index counts code cells from 1). Raises NotebookError if it can't start."""
    path = Path(path)
    if not path.is_file():                     # before the imports: a wrong path is the more useful error, with or without the runner
        raise NotebookError(f"{path} does not exist")
    try:
        import nbformat  # lazy: dev dependency (nbformat), not installed in production
        from nbclient import NotebookClient  # lazy: dev dependency (nbclient), not installed in production
        from nbclient.exceptions import CellExecutionError, CellTimeoutError  # lazy: dev dependency (nbclient), not installed in production
    except ImportError as e:
        raise NotebookError(f"the notebook runner is not installed ({e.name}): run uv sync") from e
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")              # a cell without an id (older notebooks): given one below
            nb = nbformat.read(path, as_version=4)
    except Exception as e:  # noqa: BLE001 -- a broken file is reported, not raised from deep inside nbformat
        raise NotebookError(f"{path} is not a notebook Jupyter can read ({type(e).__name__}: {e})") from e
    for c in nb.cells:
        c.setdefault("id", uuid.uuid4().hex[:8])
    code = [c for c in nb.cells if c.cell_type == "code"]
    position = {id(c): i for i, c in enumerate(code, 1)}
    done = {"n": 0}
    printed: list[str] = []

    def started(cell, cell_index, **_):
        done["n"] = position.get(id(cell), done["n"])
        if on_cell:
            on_cell(done["n"], len(code), cell, None)

    def executed(cell, cell_index, **_):
        text = "".join(o.get("text", "") for o in cell.get("outputs", []) if o.get("output_type") == "stream" and o.get("name") == "stdout")
        if text:
            printed.append(text)
        if on_cell:
            on_cell(position.get(id(cell), done["n"]), len(code), cell, text)

    client = NotebookClient(nb, timeout=timeout, kernel_name="python3", resources={"metadata": {"path": str(path.parent)}},
                            on_cell_start=started, on_cell_executed=executed)
    began, error = time.monotonic(), None
    try:
        client.execute(stderr=subprocess.DEVNULL)         # the kernel process's own chatter; a cell's errors come back in its outputs
    except CellTimeoutError:
        error = f"cell {done['n']}: took longer than {timeout} s (raise it with --timeout)"
    except CellExecutionError as e:
        error = f"cell {done['n']}: {e.ename}: {e.evalue}"
    except Exception as e:  # noqa: BLE001 -- the kernel did not start: nothing ran, the file stays as it was
        raise NotebookError(f"could not start the Python kernel ({type(e).__name__}: {e})") from e
    nbformat.write(nb, path)
    return Ran(path, done["n"], len(code), time.monotonic() - began, error, printed)
