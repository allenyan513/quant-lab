---
paths:
  - "qf/**"
  - "strategies/**"
---

# The `qf` framework

The design and every decision behind it: issue #83 (Chinese, kept current — sections 10b–10e and 13 record what changed after the first draft). Read the relevant section before changing a module; when a decision changes, edit the issue body and add a comment saying what changed.

**One sentence**: a strategy file only answers "at time t, what do I want to hold"; qf does the rest — data (only what was known at t), the clock, weights → orders → fills, costs, reports, the paper ledger. The same strategy file runs in a backtest, on paper, and later live, unchanged.

## Four principles (do not trade them away for convenience)

1. **Point-in-time correctness is the framework's job, not the strategy's.** A strategy's only way to data is its `Context`, which returns only rows with `known <= as_of`. That filter lives once, in `qf/data/context.py`. Never give a strategy another path to data (a raw `Data`, a `DataStore`, a parquet read) — see `data.md`.
2. **Strategies give weights, not orders.** `create_targets()` returns target weights; the execution layer turns the difference into orders. Even event-driven strategies (later) go this way: return `None` to keep holdings, or change a few names.
3. **One time model, three ways to run.** Backtest, paper and live share `decision → target weights → orders → fills`; only the data source, the fill price and where fills are written differ. Do not build a second loop for paper or live.
4. **Every run is reproducible and checkable.** A run = strategy code version + params + data version (`DataStore.version()`); its folder can recompute the same numbers. Key research results are pinned as acceptance tests (`testing.md`).

## Layout

| Module | What lives there |
|---|---|
| `qf/calendar.py` | Trading sessions (derived from the data, not holiday rules), month / week ends, N sessions after |
| `qf/data/` | `DataStore`, `schema`, `Context` / `Data`, the importer, the FMP update, market-cap reviews, backups — `data.md` |
| `qf/strategy/` | `base.py` (`Strategy`, `Schedule`, `FILLS`), `risk.py` (step 4: `MaxWeight`, `MaxSectorExposure`), `execution.py` (step 5: `Execution` — fill, `min_trade`), `signals.py` (sector rank, centering), `construct.py` (`top_fraction`, `top_k`, `equal_weight`, `cap_weight`, `max_weight`, `long_short`), `optimize.py` (HiGHS LP), `model.py` (`ModelScore`: walk-forward-trained scores), `benchmark.py` (`HoldUniverse`) |
| `qf/sim/` | `engine.py` (`simulate`, the reference loop), `fast.py` (`simulate_fast` / `simulate_weights`, same numbers on numpy arrays — diff < 1e-12), `costs.py` (`SizeTier` = P5's table, the default; `Impact(aum=...)`; `NoCosts`), `capacity.py`, `financing.py` (borrow fees, Reg T margin) |
| `qf/analytics/` | `performance`, `stats` (Newey-West, HAC, bootstrap), `exposures`, `attribution` (Brinson-Fachler), `report.py` (`report.md`), `html.py` (self-contained `report.html` with inline SVG) |
| `qf/research/` | `ic.py` (`study()`: sector-neutral Rank IC, by year, fifths, decay), `factors.py` (the factor list the CLI and the web page use: SUE + P8's 18), `labels.py` (future returns — the ONLY place that looks ahead, never through `Context`), `walk_forward.py` (purge / embargo) |
| `qf/live/` | `ledger.py` (the append-only paper ledger), `paper.py` (`run` / `mark` / `status` / `check` / `compare`) |
| `qf/backtest.py` | `run_backtest()`: simulate, benchmarks, analysis, `runs/<id>/`, registry entry |
| `qf/runs.py` | The trial registry (`registry/`): versions vs runs, PSR, Deflated Sharpe |
| `qf/api/` | The local web's FastAPI app — `web.md` |
| `qf/__main__.py` | The CLI (`python -m qf ...`); its docstring is the command list — keep it in step with README.md |
| `qf/paths.py` | Every location, with its env override: `QF_DATA_DIR` (store), `QF_REGISTRY`, `QF_LEDGER` |
| `strategies/` | One strategy per file, found by its `name` (`qf.__main__.strategies()`) |

**Dependencies run one way.** Research stages may `import qf`; **`qf` never imports `research/`** — a rule it needs (Newey-West, the cost table, the announcement timing) gets its own clean copy in `qf`, and the old research version is only the reference an acceptance test compares against. Inside `qf`, `qf/api` imports everything and nothing imports `qf/api` except the CLI that starts it (`qf/__main__.py`, for `qf web`). Strategies reach data only through their `Context` — no `DataStore` / `Data`, no store or update modules, no file reads. `tests/test_boundaries.py` checks all of these on every import, including ones inside functions.

## Writing a strategy

```python
class SueLargeCaps(Strategy):
    name = "sue_large_caps"                 # the CLI / web / ledger name; unique across strategies/
    schedule = Schedule.month_end()         # month_end | week_end | daily
    fill = "next_close"                     # the default; see below
    params = {"min_mcap": 10e9, "top": 0.2} # every tunable number lives here (it is recorded and hashed)

    def select(self, ctx): ...              # 1. which companies to consider
    def update(self, ctx, sids): ...        # 2. a score each: higher = better; NaN = no view
    def create_targets(self, ctx, scores): ...  # 3. weights summing to 1; None = keep holdings
    risk = (MaxSectorExposure(0.3),)        # optional: rules that cut the target; the cut goes to cash
    execution = Execution(min_trade=0.005)  # optional: changes under 0.5% of NAV are not traded
```

- Keep the steps separate: `study()` calls `update()` alone, so the research and the backtest run the same code, and a portfolio rule can change without touching the scoring.
- The five steps and their method names are QuantConnect's (`base.py`'s docstring has the table): `select` (universe selection), `update` (alpha), `create_targets` (portfolio construction), `manage_risk` (risk management), execution. Keep new steps or hooks on QuantConnect's names too: a strategy may later run on LEAN behind an adapter (2026-10-28). `decide()` runs 1–4, so the risk rules hold in both engines and both paper paths; every path applies step 5 the same way. A strategy without `risk` / `execution` records exactly what it did before (`describe()`), so its registry version does not move.
- No magic numbers in the methods — put them in `params`. A registry version hashes the class source + params + fill + costs + universe + period; a number buried in code still changes the version, but no one can read it off the report.
- The module docstring says what the strategy is and which research result it reproduces (see `strategies/sue_large_caps.py`).
- Changing an existing strategy's logic makes old `runs/` and ledger periods incomparable. Prefer a new class / name for a new idea; the old one stays for the record.

## Fills, universes, costs: the defaults and when to override

- **`fill`**: the short form of `execution = Execution(fill=...)` (kept in step). `next_close` is the default (closest to "decide after the close, trade the next day"). P5–P12 all used **`same_close`** — pass it explicitly only to reproduce them. Never change the default to make a number look better.
- **`universe`**: `"qf"` (the default) uses qf's own point-in-time `eligible` and leaves out the hand-reviewed wrong market caps. `"p6"` swaps in P6's legacy values (its `eligible` looks one month ahead, design doc 10b) — only for reproducing P5–P12.
- **`costs`**: `SizeTier()` (P5's table) is the default so reproductions hold. `Impact(aum=...)` and `capacity=True` are opt-in.
- **Benchmarks are strategies**: `HoldUniverse` holds the strategy's own universe equal- and size-weighted, through the same engine, so universe, delistings and timing match. Reports always show both — the answer to P10's "benchmark trap". The one weighted like the strategy (`params["weighting"]`) comes first and is the main benchmark (`main_first`); SPY (`etf_daily`) is drawn after them as a market line, bought at the first fill and held (`hold_etf`).
- **Weights, not shares, in the engine.** The paper ledger converts to whole shares only when it places an order; the default paper account is **$1M** (`qf.live.paper.ACCOUNT`; $100k left ~16% cash across ~146 names).

## What a run writes

| Where | In git? | What |
|---|---|---|
| `runs/<id>/` | no | `run.json` (strategy, params, git commit + dirty flag, data version, fill, costs), `daily.parquet`, `holdings.parquet`, `trades.parquet`, `report.md`, `report.html` |
| `registry/<stamp>_<strategy>_<hash>.json` | **yes** | one file per backtest or `study()` — the commit time is the evidence a version was tried; one file per entry so parallel branches never conflict. Feeds the report's Trials section (Deflated Sharpe) |
| `ledger/<strategy>/` | **yes** | the paper ledger: decisions, orders, fills, marks. The commit time is the proof a decision was written before its returns were known |

- Do not delete or rewrite registry entries to make a Deflated Sharpe look better; that is the point of keeping them.
- Do not hand-edit a ledger. `paper run` refuses a date that is not on the strategy's schedule (unless `force`) and refuses while an earlier decision is still unfilled; `paper mark` fills it at the fill session. A decision only counts as "written beforehand" if it is run before that fill session — the web's paper page says when that window has closed. Allen reviews and commits the ledger.
- `register=False` (`run_backtest`, `study`) for anything that is not a real trial — tests, quick checks.

## Speed

- One `Data` is shared by every `Context` of a backtest; tables load once. Month-end snapshots are cached per month.
- For heavy daily strategies use `engine="fast"`, or `simulate_weights()` with a precomputed weight table. Any engine change must keep `loop` and `fast` equal (`tests/test_fast.py`).

## Brokers

`qf` writes order lists; **it never places a live order on its own**. IB Gateway paper routing is being designed (issue #51); anything that sends orders goes through the same `decision → orders → fills` chain and the ledger, and real-money routing is Allen's decision, not a default.
