---
paths:
  - "tests/**"
---

# Tests (`tests/`, pytest)

```bash
.venv/bin/python -m pytest            # everything (~70 s, 129 tests on 2026-10-27)
.venv/bin/python -m pytest -q tests/test_engine.py -k fill
```

**The local run is the one that counts.** CI runs only on the `dev → main` release PR and has no `data/` (gitignored), so every test that needs the store skips there. Run the full suite locally before pushing any work branch and say in the PR that it passed (CLAUDE.md).

**In a `.claude/worktrees/*` checkout** there is no `data/` or `.venv/` (both gitignored), so store tests would skip or fail on missing research files. Link them from the main checkout first — `.gitignore` ignores `/data` and `.venv` as symlinks too:

```bash
ln -s ~/Github/quant-lab/data data && ln -s ~/Github/quant-lab/.venv .venv
```

`.env` is copied into new worktrees by Claude Code itself (`.worktreeinclude`); `data/` is too big to copy and `.venv/` holds absolute paths, so those two stay links.

## Two kinds of test

1. **Toy-market tests** (no store): a made-up market small enough to compute by hand — `test_engine.py`'s `world(tmp_path)` (a few stocks, fixed daily `RET`, optional delisting) and its `Fixed` strategy are reused by `test_analytics`, `test_costs`, `test_fast`, `test_long_short`, `test_paper`, `test_registry`. These run in CI. **Pin the number you derived by hand and show the arithmetic in a comment** (`test_costs.py`: `cost = 0.0002 + SIGMA_A * np.sqrt(part)  # $50B: spread tier 0.02%`). Prefer extending this world to inventing a new fixture.
2. **Store tests** (real `data/qf/`): use the session fixtures in `conftest.py` — `store` (skips when there is no store), `data`, `engine_data` (`Data(engine=True)`), `apple`. Load `Data` through these; a second `Data(...)` per test reloads hundreds of MB.

## What must stay true

- **No look-ahead**: `test_lookahead.py` scrambles every row with `known > as_of` and requires every `Context` answer — and every strategy's decision — to be identical. A new `Context` method or dataset must be covered here; a new strategy in `strategies/` should be too.
- **Point-in-time boundaries**: `test_context_pit.py` pins real cases on the edge of each `known` rule (AAPL's January release waits for February, an after-close filing waits a session, earnings age counts from the announcement, simulator datasets are refused). Every new dataset or timing rule gets a case like these.
- **Reproductions are acceptance tests**: `test_reproduce_p10.py`, `test_matches_research.py`, `test_model_score.py` pin qf against the research numbers (P10.5's SUE $10B+ backtest, P9.2's Ridge IC, P6 / P10 data agreement — the figures are in design doc section 12). **Never loosen a tolerance or update a pinned research number to make a change pass** — a gap means the change altered behaviour; find out why, and if it is an intended data fix, say so in the PR and the design doc.
- **The rules themselves** (no store, so they run in CI): `test_docs.py` — every path CLAUDE.md and the rule files name exists, every rule's `paths:` glob matches a file; `test_boundaries.py` — the import boundaries of `framework.md` / `data.md`. When one fails after a move, fix the doc or the import, not the test.
- **Two engines agree**: `test_fast.py` keeps `simulate_fast` within 1e-12 of `simulate`. A change to one engine is a change to both.

## Hygiene

- **Tests never write into the real `registry/` or `ledger/`.** `conftest.py`'s autouse fixture points `paths.REGISTRY` at `tmp_path`; ledgers in tests are `Ledger(name, root=tmp_path / "ledger")`. Runs go to `tmp_path` or `save=False`.
- `pytest.approx` with a tolerance you mean; a shape check (`> 0`, `len(...)`) is a supplement, never the test of a formula.
- Every threshold gets a case **exactly on the line and one either side** (the `known == as_of` session, the 120-day age limit, the $10B cut): `>` vs `>=` flips are the bugs that survive. Beware float — `0.3 - 0.2 > 0.1` is False, so that "boundary" is not one.
- Every guard / `raise` / fallback branch gets a case that takes it. A checker (the cap checks, the jobs' refusals, `test_docs` / `test_boundaries` themselves) must be fed a broken input per rule — running it only on the real repo proves nothing about its checks.
- **No vacuous passes**: no `if …: assert` (choose inputs that make the branch run); a loop over companies, months or files asserts it visited something (`assert len(files) > 50`) and labels what failed; prefer collecting `(what, why)` failures into `assert bad == []` over one assertion per row.
- Inject the date (`as_of`, `through`, `today` parameters); never compare against `pd.Timestamp.now()`.
- Never read both sides from the same result: `assert nav == start * (1 + ret)` with `ret` from the same run passes when both are wrong. Pin the hand-derived number; keep an identity like that only beside it.
- Name a test after the behaviour it pins (`test_decision_waits_for_its_fill_then_tracks_the_backtest`); the module docstring says what the file guards.
- `tests/test_api.py` uses FastAPI's `TestClient` on `create_app(Data(toy_store(tmp_path)), web_dist=None, ...)` — a toy store, so it runs in CI; pass `runs_root` / `ledger_root` temp folders for anything that writes.

## Checking a test's worth (mutation check)

Before merging a test for a formula, a timing rule or a guard, **break the source on purpose** — flip the comparison (`<=` → `<` in the `known` filter), drop a term (the borrow fee, a cost tier), swap a sign, shift a session by one — run the file, and confirm it goes red. If it stays green, the test is not guarding that line. Revert, then say in the PR which mutations were tried (the `## 风险` section's "how it was checked").
