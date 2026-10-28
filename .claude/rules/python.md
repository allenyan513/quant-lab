---
paths:
  - "**/*.py"
---

# Python conventions

- **Environment**: Python 3.11, one venv at `.venv/` (uv). Always run through it: `.venv/bin/python -m qf ...`, `.venv/bin/python -m pytest`. Install with `uv pip install --python .venv/bin/python -r requirements.txt` and `-e .`. `requirements.txt` pins versions (including research-only torch / lightgbm); `pyproject.toml` declares qf's own deps (`pandas numpy pyarrow duckdb scipy`, extras `dev`, `web`). A new qf dependency goes in both.
- Every module starts with a **docstring that says what it is for and shows how it is called** (`store.py`, `context.py`, `update.py` are the models) — often the usage block is the best documentation of the module. Then `from __future__ import annotations` (package `__init__.py` files excepted).
- Type hints on public functions, modern syntax: `str | None`, `dict[str, float]`, `pd.Series` / `pd.DataFrame` / `pd.Index` for return types. `@dataclass(frozen=True)` for small records (`schema.Dataset`).
- Comments and docstrings explain **why** and cite where a rule came from: a research stage (`P10`, `P6 step 3`), a design-doc section (`design doc 10e`), a real case (`AT&T's TBB`, `DELL 2026-06`). Keep that habit — it is how a rule stays traceable to the evidence behind it.
- English identifiers, comments and docstrings in code; Chinese in the docs (the `documentation` issues, `README.md`, `research/README.md`) and in the web's UI text.
- Money and returns: returns are decimals (0.012), market caps in dollars (`10e9`), never percent or "billions" units in code.
- Dates: `pd.Timestamp` inside; `YYYY-MM-DD` / `YYYY-MM` strings only at the edges (CLI, JSON, file names).
- Vectorise with pandas / numpy; a Python loop over sessions is fine in the reference engine (`sim/engine.py`, where clarity wins), not over rows of a table.
- Errors are explicit and tell the user what to do: `raise ValueError(f"universe must be 'qf' or 'p6', not {universe!r}")`, `SystemExit("no strategy named ... (found: ...)")`. Do not swallow exceptions.
- No secrets in code: keys come from `.env` (`FMP_API_KEY`, `SEC_USER_AGENT`, `R2_*`).
- No linter or formatter is configured; match the surrounding file (4-space indent, double quotes, lines up to ~120).
