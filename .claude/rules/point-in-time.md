---
paths:
  - "quantlab/features/**"
  - "quantlab/models/**"
  - "quantlab/engine/**"
  - "strategies/**"
---

# Features, models, algorithms: only data known "at the time" is visible

How it works, for people: `docs/how-it-works/3-point-in-time.md`, `5-engine.md`, `7-features.md`. For the interfaces read the code: `quantlab/data/portal.py` (point-in-time reads), `quantlab/features/api.py` (features table), `quantlab/models/` (how models are found; the models themselves are `strategies/<name>/model_<version>.py`), `quantlab/engine/` (engine).

## Read data only through `DataPortal`

- Don't use `Store.read`, and don't open Parquet files yourself. `DataPortal` returns only rows with `known_date <= visible_through`.
- When `as_of` is a `date`, that day's data is not visible (00:00 that day); when it is a `datetime`, that day's data is not visible before 16:00 (US Eastern).
- The engine moves the clock each day with `portal.at(as_of)`, sharing the cache; don't construct a new one every day.
- `DataPortal(store, as_of=None)` (everything visible, including the future) **is not allowed here**. It may be used in `quantlab/research/`
  for evaluations such as "returns afterwards" (`quantlab/research/evaluate.py`), and elsewhere only as the base that `.at(day)` portals are made from
  (engine `context.py`, `features/api.py`, `jobs/steps.py`) or for calendar/latest-day lookups; it is never handed to feature, model or algorithm code.
- `tests/test_point_in_time.py` checks all of this from the code (well under a second, every `check.sh`): in features, models and strategies no
  store, Parquet, DuckDB or `quantlab.research` imports, no `portal.store`, `market_portal`, `.at(None)` or `date.today()` / `now()`;
  a new `DataPortal(...)` with no `as_of` outside `quantlab/research/` fails until it is added to `FULL_PORTALS` with its reason (say so under Risk).
- Returns use prices with `adjust="total"`; comparing prices only across a split uses `"split"`.

## Your own data (`data/mine/`, `quantlab/data/mine.py`)

- A user's own tables go in `data/mine/<name>.parquet`; the program doesn't sync or clean them. They are also read only through DataPortal: `portal.mine(name)`, or `self.mine(name)` in an algorithm.
- Conventions: `date` is required; `known_date` is optional (if missing, it counts as known after the close on `date`); per-security data must have `sid`. Reads filter on `known_date` (or `date`) `<= visible_through`.
- When helping someone write data, think `known_date` through (the moment news came out, the day results were announced); get it wrong and the backtest peeks at the future.

## Trading (`quantlab/engine/brokerage.py`)

- There is one set of fill rules, shared by backtests and paper trading (`quantlab/live/paper.py` runs each night as one `engine/api.live_run` with the same Broker; `engine/paper.py` only adds a seeded account with its open orders and per-day positions): an order placed at time t fills at the raw open of the first open after t, plus slippage and commission;
  at the open the day's splits and dividends are applied first, and at the close equity is marked at the close price; a close 5x away from the last accepted close is held back (accepted after 3 closes in a row); a position is closed out the first day with no price after its `delistings` record, or after 60 days with no price and no record, with the usual costs; a price judged wrong doesn't count as missing; a dividend at or above the last accepted close is not paid (bad data). The account is a cash account unless the strategy chooses margin (`set_brokerage_model(..., AccountType.MARGIN)`): buys beyond the cash and shorts are rejected when placed, not filled on credit (#401). Shorts (margin only) pay a borrow fee each night (`SHORT_BORROW_RATE`, per stock `set_borrow_rate`). Cash earns, and margin debt pays, interest each night at the 1-month Treasury yield known at the previous close (cash earns it less `CREDIT_SPREAD`, debt pays it plus `DEBIT_SPREAD`; `DataPortal.treasury_yield`). A margin account below its maintenance margin at a close gets a margin call: orders that fill at the next open (`on_margin_call`). Changing the rules means changing this one file, with tests.
- The brokerage simulation uses `engine.market_portal(day)` (the portal at that day's close) for open prices and corporate actions; **it is for the brokerage only, not for algorithms**.
- The four-step framework (`framework.py`) runs once every day at the close: portfolio construction emits new targets only when the active insights change; risk management looks every day; orders still fill at the next open.
- Algorithms that don't trade (insights only) don't write trading outputs (`equity.csv`, `trades.csv`, trading statistics) and don't touch extra data.

## Daily insights and results (`quantlab/engine/results.py`, `quantlab/live/outputs.py`)

- The insights an algorithm emits (`emit_insights` or the Alpha of the four-step framework) are written by the engine to one file per day: `insights/<date>.json` in the run directory.
  `ql backtest --evaluate` puts the `magnitude` of the up insights on the ruler as the score.
- The platform has only one output to the outside: for strategies with `"outputs": {"enabled": true, ...}` in `strategies/<ID>/config.json`, the daily pipeline runs live once a day
  and writes that day's insights, wrapped, to `results/<ID>/<date>.json` in the bucket (never changed once written) and `results/<ID>/index.json`.
  On the owner's optional cloud deployment, outsiders read them from `/files/results/…` with the read-only token; tiering, publishing and the rest of the business are not the platform's job.
- Ranking strategies: stocks that got a score are emitted as `UP` with the score in `magnitude` (higher = more favoured); stocks without a score are emitted as `FLAT` with the reason in `tag`.
- **Switching an output strategy's version** (e.g. v5 → v6), in this order, never reversed:
  1. First backfill the features the new version uses into the daily grid (`ql admin features build --grid D …`);
  2. `ql admin results history <ID> --version v6 --from <a year before the switch date> --to <the day before the switch date>` (needs bucket write access: `~/.config/quantlab/prod.env`),
     written to `results/<ID>/history/v6/`. Readers who see the version change go read it, so the stock-page charts stay continuous;
  3. Change `version` in `strategies/<ID>/config.json` and merge into `main`; if the switch happens later than planned, rerun the same command with `--to` moved to the day before the switch.
- Results missing for a day: `ql admin results produce <ID> --date <date>` (skipped if already there).
- Changing the results file format (`outputs.FORMAT`) changes the external interface: spell it out under "Risk" in the PR and notify the readers.

## Training a model inside a strategy (`quantlab/engine/training.py`, 2026-12-02)

- `self.train(date_rule, time_rule, fn)` (also `self.schedule.training`) runs `fn` before the other events at that time; `self.train(fn)` in `initialize` runs on the first day at 00:00.
- `self.training_data(names, Label.forward_rank(h), grid, first, every)` gives only rows whose answer is already known (rating day + h trading days <= the last visible close):
  the point-in-time portal cuts it, the same cut as research's `short_signal.walk_forward`. Don't build labels any other way in a strategy.
- `self.models.save(name, model, data)` keeps the model in the run's object store and adds a row to run.json `"training"`; `self.models.latest(name)` scores.
  The `.pkl` files stay on the laptop (`mirror.upload` skips them); only their `.json` descriptions go up.
- **Backtests only**: in live mode `self.train` raises. Strategies with daily outputs score with a frozen model: `strategies/<name>/model_<version>.py`, loaded by `quantlab/models/`
  (one file per version; a trained one is sha256-checked); a backtest that starts on or before such a model's `TRAINED_THROUGH` is flagged "In-Sample Model".
- `ql backtest` prints each model's in-sample against out-of-sample result when the run trained models (`quantlab/research/evaluate.py` `evaluate_training`,
  written to `training_evaluation.json`). Reference strategy: `strategies/short_7d_wf/`.

## Writing a feature (`quantlab/features/`)

```python
@feature("name", quarters=8, bars=0, source="paper or old-research reference", note="how it differs from the old definition")
def name(x: Inputs) -> pd.Series:      # row index sid, higher is better, empty where it can't be computed
    ...                                 # arithmetic only: the framework fetches the data by the point-in-time rules into x.q, x.close
```

- The name is the column name in the `features` table; registering it twice raises an error.
- Features that use statements go through `fresh(x, s)`: if the latest statement's period end is more than 200 days old, it counts as unknown. There is no `late_filing`; a period that isn't visible yet naturally falls back to the previous one.

## Tests

- Use the fixtures in `tests/conftest.py` (`store`, `portal`…). `quantlab/testing/cases.py` has deliberately set-up cases (late statements, ticker changes, delistings…);
  check whether one already exists first, and add one only if none does and the test really needs it.
- A point-in-time change gets at least one test: "before X is announced, with `as_of` one day earlier, X is not in the result".
