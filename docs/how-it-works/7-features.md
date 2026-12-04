# The feature library

A feature is one number per stock per day, computed only from data known before that day: a company's return on capital, its 12-month momentum, its 14-day RSI. The platform computes every feature for the whole stock pool and stores them in one table, so strategies, studies and the daily results all read the same numbers. This page explains what a feature is, the stock pool, the two grids, how the table is built, and how to read it.

## What a feature is

```mermaid
flowchart LR
    D["rating day D"] --> P["portal.at(D)<br/>00:00 of D: data up to<br/>the D−1 close"]
    P --> I["Inputs: the stock pool,<br/>the last N quarterly statements,<br/>the last N daily closes"]
    I --> F["your function<br/>arithmetic only"]
    F --> S["one value per stock<br/>(a Series indexed by sid)"]
    S --> T["one column of the<br/>features table"]
```

A feature is a Python function registered with `@feature`. The platform fetches its inputs under the point-in-time rules and the function only does arithmetic, so a feature can't peek at the future even by mistake.

```python title="quantlab/features/fundamental.py"
@feature("gross_profitability", quarters=4, source="Novy-Marx 2013")
def gross_profitability(x):
    """Gross profit over the latest four quarters ÷ total assets (latest quarter)."""
    assets = x.item("total_assets")
    return fresh(x, x.ttm("gross_profit") / assets.where(assets > 0))
```

| Part | Means |
|---|---|
| The name (`"gross_profitability"`) | The column name in the features table. Registering a name twice is an error |
| `quarters=N` | How many recent quarterly statements the function needs, in `x.q`. Amounts are already in US dollars, converted at the D−1 exchange rate |
| `bars=N` | How many recent daily closes, in `x.close` (adjusted for splits and dividends; rows are days, columns are stocks; the last row is D−1) |
| `volume_bars=N` | How many recent days of dollar volume, in `x.dollar_volume` |
| `source`, `note` | Where the idea comes from, and how it differs from an older definition. Shown on the dashboard |

`Inputs` has helpers for statements: `x.item(name, q)` (one quarter; `q=0` is the latest visible), `x.quarters(name, n)`, `x.ttm(name)` (sum of the last four quarters, only if they are four consecutive quarters) and `x.age_days()`.

**The freshness rule.** Fundamental features go through `fresh(x, value)`: if the company's latest visible quarter ended more than 200 days before D, the value is empty. A company that is late with its report simply keeps its previous quarter until the new one is published, so there is no "late filing" flag.

When a value can't be computed (too little history, a missing item, a non-positive denominator) it is empty (NaN), never zero.

## The stock pool

```mermaid
flowchart TB
    A["all securities at D−1"] --> B["common stocks, not ADRs,<br/>not delisted, with a close on D−1"]
    B --> C["one security per company:<br/>the most traded one"]
    C --> R["price ≥ $1 and a market cap:<br/>ranked by market cap → universe_rank"]
    R --> U["in_universe = rank ≤ 3,000<br/>and 60-day median dollar volume ≥ $1M"]
```

The pool is called `us_top3000_adv1m`. Every feature is computed for the candidates of each rating day, and `in_universe` marks the pool: roughly the 3,000 largest US common stocks that trade at least $1 million a day. The rules, computed point in time from data up to the D−1 close (`quantlab/features/universe.py`):

1. Candidates: common stocks (not ADRs) that aren't delisted and have a close on D−1.
2. One security per company: the one with the largest 60-day median dollar volume (raw price × volume).
3. Stocks priced at $1 or more with a known market cap are ranked by market cap: `universe_rank`.
4. `in_universe` is true for rank ≤ 3,000 with a 60-day median dollar volume of at least $1 million. The median needs trades on at least 20 of the 60 days.

Ties are broken by sid, so the pool is the same every time you compute it. There is no index-membership data: you can't ask for "the S&P 500 on that day", but you can take the largest N by `market_cap` or `log_cap`.

## The daily grid and the monthly grid

```mermaid
flowchart LR
    D1["grid D: a row set<br/>for every trading day"] --> M["grid M: the grid D rows<br/>of each month's first trading day,<br/>copied and labelled M"]
    D1 --> S1["daily strategies,<br/>daily results"]
    M --> S2["monthly strategies,<br/>long-horizon studies"]
```

The features table holds two grids, told apart by the `grid` column:

| Grid | Rows for | Used by |
|---|---|---|
| `D` | every trading day | strategies that rebalance daily or weekly, the daily results, short-horizon research |
| `M` | the first trading day of each month | monthly strategies and the ruler's monthly studies |

The monthly rows are copies of the daily rows on month starts (`with_month_rows`): the same day computed twice gives the same numbers, so the grid is just a label. How far back each grid goes depends on how far it was backfilled; `ql admin store info` shows the features table's date range. On the fake test data the monthly grid starts in January 2020 and the daily grid only covers its last few weeks (from 2024-11-18).

**Which data a row uses.** The row for day D is built from data up to the D−1 close, and its `known_date` is D−1. So it becomes readable at the D−1 close, the evening before D.

## The features table

One row per candidate stock, rating day and grid. Key: `sid`, `date`, `grid`.

| Column | Means |
|---|---|
| `sid` | The security id (stable across ticker changes) |
| `date` | The rating day D |
| `grid` | `D` or `M` |
| `known_date` | D−1: the close whose data the row uses |
| `symbol` | The ticker on D−1 |
| `company_id`, `price`, `market_cap`, `adv_60d` | The company, the raw D−1 close, market cap, 60-day median dollar volume |
| `universe_rank`, `in_universe` | Rank by market cap, and whether the stock is in the pool |
| `stmt_age_days` | Days from the latest visible quarter's end to D |
| one column per feature | `roic`, `momentum_12_1`, `rsi_14`, … |

## How the table is built

```mermaid
flowchart LR
    P["daily pipeline<br/>(every trading day)"] --> B["build_features<br/>for the next trading day,<br/>grid D"]
    O["ql admin features build<br/>(owner: backfills)"] --> B
    B --> W["with_month_rows<br/>(copies month starts as M)"]
    W --> X["write_features:<br/>merge by key,<br/>one new data version"]
    X --> C["feature_coverage<br/>(for the dashboard)"]
```

Every trading day, after the data update and its checks, the daily pipeline builds grid D for the next trading day and writes it as part of a new data version ([The daily pipeline](4-daily-pipeline.md)). Rows written for the same key replace the old ones.

Backfills, a new feature's history, or a rebuilt range are done with `ql admin features build`:

```bash
uv run ql admin features build --grid D --from 2024-01-02 --to 2024-12-31 --dry-run   # compute and print coverage, write nothing
uv run ql admin features build --grid D --date 2024-12-02 --only rsi_14,ma_200          # only these columns; the others in the table are kept
```

Writing the table writes the shared data, so on your laptop (a read-only copy) only `--dry-run` and `--stage` work; the rest is refused. Production data changes only through code merged into `main` and run by the owner or the pipeline ([Accounts and permissions](9-accounts-and-permissions.md)). `--stage <dir>` computes year by year into local files without writing, and `ql admin features push <dir>` writes them as one version; that is how long backfills are done.

## The catalog and coverage

- **The catalog** (`quantlab/features/catalog.json`) lists every feature's name, source, note, quarters and bars, so the dashboard can show the library without importing the code. After adding or changing a feature, regenerate it with `uv run python -m quantlab.features.catalog`; `tests/research/test_features.py` fails when it is out of date.
- **Coverage** is, for each feature, the share (%) of the pool with a value on the latest monthly rating day. The daily pipeline computes it right after building the table and stores it in the `feature_coverage` table, which the dashboard's Features page reads.

## The features there are

```mermaid
flowchart LR
    F["26 features"] --> A["fundamental<br/>from quarterly statements"]
    F --> B["price<br/>classic return factors"]
    F --> C["technical<br/>raw inputs for models"]
```

| Family | File | Examples | Notes |
|---|---|---|---|
| Fundamental | `quantlab/features/fundamental.py` | `roic` (operating income, last four quarters ÷ debt + equity), `earnings_yield` (net income ÷ market cap), `gross_profitability`, `profit_stability`, `sue` (this quarter's net income vs a year ago, scaled by how much that change usually varies) | Larger is better. Empty when the latest quarter is over 200 days old |
| Price | `quantlab/features/price.py` | `momentum_12_1` (return from 12 months to 1 month ago), `reversal_1m` (last month's return, negated), `low_volatility` (a year's volatility, negated) | Larger is better: the two "negated" ones are flipped so that holds |
| Technical | `quantlab/features/technical.py` | `ret_5d`, `rsi_14`, `ma_200`, `high_52w`, `range_20d`, `vol_20d`, `volume_1d`, `down_volume_10d`, `log_cap` | Raw material for machine-learning models: **not** "larger is better" |

The full list with each definition: `ql admin features list`, or the dashboard's Features page.

```bash
uv run ql admin features list
```

```text
roic                 needs 4 quarters  source: qc-lab #7; model_v1
                     Operating income over the latest four quarters ÷ invested capital. Invested capital ≤ 0 or missing = not computable.
                     differs from the old definition: Invested capital = total_debt + total_equity (missing debt counts as 0). …
earnings_yield       needs 4 quarters  source: qc-lab #9; model_v2
…
```

## Reading features in a strategy

```mermaid
flowchart LR
    O["09:00 on D<br/>(before the open)"] -->|sees| R1["row for D<br/>data to the D−1 close"]
    C["16:00 on D<br/>(on_data, the framework)"] -->|sees| R2["row for D+1<br/>data to the D close"]
```

```python
f = self.features(names=["log_cap", "rsi_14", "ma_200"], grid="D")
```

`self.features(...)` returns the newest rows you can see at this moment, indexed by `Symbol`:

- **Only the pool**, unless you pass `symbols=[...]` (then those stocks, in the pool or not) or `only_universe=False`.
- **Which day.** Before the open on D you get the row for D. At the close of D (in `on_data` or an `AlphaModel`) the row for the next trading day is already known, because it uses D's close; that is the one you get. The `date` column says which.
- **Pass `grid` explicitly.** Without it you get whichever grid has the newer row; when both have the same day, a backtest takes `M` and a live day takes `D`. With only a monthly history, that can be a row from weeks ago.
- An empty table means there is no row yet for that grid (for example before the daily grid starts). Return early when it is empty.

On the fake data, at the close of 2024-12-02:

```text
2024-12-02 16:00:00 [LOG] close grid D row 2024-12-03 known 2024-12-02
       symbol  in_universe     rsi_14    ma_200
C005     C005         True  47.046820  0.091943
C006     C006         True  57.134079  0.014818
```

## Reading features in research

```python
from quantlab.research.read import read

f = read("features", columns=["sid", "date", "grid", "in_universe", "roic"], first="2020-01-01")
```

In a notebook you may read the whole table at once (research is allowed to see everything; the rule is that the *answers* come from the future, never the inputs). `load_panel` gives you the pool's rows for every rating day with the future returns attached: [Research tools](8-research-tools.md#panels-and-reads). `DataPortal(store).features(on=day, grid="M")` returns one day.

## Pitfalls

> [!WARNING]
> **`ma_20`, `ma_50`, `ma_200` are not moving averages.** They are how far the D−1 close is above its average: `close ÷ average − 1`. `ma_200 > 0` means "above the 200-day average".

- **Don't shift again.** The row for D already uses data up to D−1. Lagging it by another day in your own code throws away a day.
- **Technical features have no "good" direction.** A high `rsi_14` isn't better or worse; ranking by it alone is a choice you make, not the feature's meaning.
- **Three features are negated** so that larger is better: `reversal_1m` (a big recent loser scores high), `low_volatility` and `profit_stability` (steadier scores high). `high_52w` is always ≤ 0 (0 = at the 52-week high).
- **Long windows start late.** `momentum_12_1` and `low_volatility` need about a year of prices; `rsi_14` takes 253 bars. In the first year of data, and for newly listed stocks, they are empty.
- **Fundamentals are the latest published quarter**, which can be one or two quarters behind the calendar. `stmt_age_days` tells you how old.
- **`vol_20d` and `vol_60d` are daily**, not annualized; `low_volatility` is annualized (and negated).

## Adding a feature

1. Write a registered function in `quantlab/features/` (the family's file).
2. Regenerate the catalog: `uv run python -m quantlab.features.catalog`.
3. Add a test in `tests/research/` and open a pull request.
4. Once merged, the daily pipeline computes it from then on. Its history is backfilled by the owner with `ql admin features build`.

Before building a strategy on a new feature, check it predicts anything: [Study a feature](../tutorials/4-study-a-feature.md).

## Where it lives in the code

| File | What is there |
|---|---|
| `quantlab/features/registry.py` | `@feature`, `Inputs`, the 200-day freshness rule |
| `quantlab/features/universe.py` | The stock pool `us_top3000_adv1m` |
| `quantlab/features/fundamental.py`, `quantlab/features/price.py`, `quantlab/features/technical.py` | The features |
| `quantlab/features/api.py` | `build_features`, `with_month_rows`, `write_features` |
| `quantlab/cli/features.py` | `ql admin features build`, `push`, `list` |
| `quantlab/features/catalog.py`, `quantlab/features/catalog.json` | The catalog the dashboard reads |
| `quantlab/features/coverage.py` | Coverage for the dashboard |
| `quantlab/engine/context.py` | `self.features(...)` in a strategy |
| `tests/research/test_features.py`, `tests/research/test_technical.py` | The tests |
