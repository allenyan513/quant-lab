# Explore the data in a notebook

You will open a notebook in the repo, see what tables the data has, read prices, statements and features three different ways, and save a table of your own that strategies can read.

> [!TIP]
> **You get:** a notebook in `research/my_topic/` that charts a stock against SPY, prints the features of one day, and reads back a table you saved in `data/mine/`.
>
> **You need:** [tutorial 1](1-setup.md) done (the data pulled), and VS Code or Cursor with the Python and Jupyter extensions.

## 1. Make a folder for your notebooks

Notebooks live in `research/`, one folder per topic, numbered in the order you'd read them:

```text
research/my_topic/1_first_look.ipynb
```

`research/README.md` lists the topics so far; read one finished notebook (for example `research/02_grades_short/6_baseline_7d.ipynb`) to see the house style:

- **The conclusion is the first cell**: one sentence on whether it worked, then two or three numbers. Failed ideas are written up and kept too.
- **Commit the outputs**, so the figures show when someone opens it on GitHub.
- A study that measures something is **registered** ([tutorial 4](4-study-a-feature.md)).

## 2. Pick the kernel

Open the notebook in VS Code or Cursor, click **Select Kernel** at the top right and choose the Python environment in the repo's `.venv` (Python 3.12). `uv sync` installed the kernel there, with `pandas`, `matplotlib` and everything QuantLab needs. Jupyter Lab itself is not installed; the editor runs the notebook.

Run one cell to check:

```python
from quantlab.research.read import open_store

store = open_store()
print("Data version", store.version)
```

`open_store()` first asks the online service whether there is a newer version (like every `ql` command), then opens the version you are on. The notebook can sit in any folder: the data's location comes from the settings, not from where the notebook is.

## 3. See what is there

```bash
uv run ql admin store info
```

On the fake test data it prints this; on the real data the rows run into the millions and the dates go back to the 2000s:

```text
Data directory …/fake, version 2026-12-02T1544Z-9d8af2
  calendar              1,510 rows    1 files  2019-01-02 .. 2024-12-31
  delistings                1 rows    1 files  2023-06-30 .. 2023-06-30
  dividends                72 rows    1 files  2019-03-15 .. 2024-12-16
  earnings              2,505 rows    1 files  2017-01-25 .. 2024-11-14
  estimates             1,803 rows    6 files  2019-03-01 .. 2024-09-03
  features              7,082 rows    6 files  2020-01-02 .. 2025-01-02
  ff_factors            1,582 rows    1 files  2019-01-02 .. 2024-12-31
  fx_daily              3,020 rows    1 files  2019-01-02 .. 2024-12-31
  market_cap          125,287 rows    6 files  2019-01-02 .. 2024-12-31
  prices_daily        125,287 rows    6 files  2019-01-02 .. 2024-12-31
  ratings                  40 rows    1 files  2019-01-03 .. 2024-11-06
  sectors                  80 rows    1 files  2019-01-02 .. 2023-09-01
  securities               84 rows    1 files
  splits                    2 rows    1 files  2021-03-01 .. 2022-06-01
  statements            3,053 rows    9 files  2016-12-31 .. 2024-09-30
  symbols                  85 rows    1 files  2019-01-02 .. 2023-09-01
```

The **features** table is the one you'll use most: one row per stock per grading day, with every registered feature as a column (`roic`, `rsi_14`, `momentum_12_1`…). It comes in two grids: `D`, every trading day, and `M`, the first trading day of each month. The dashboard's **Data** page shows the same list with notes on each table; the **Features** page explains each feature.

> [!NOTE]
> The fake data's daily grid covers only 2024-11-18 to 2025-01-02; its monthly grid covers 2020 to 2025. Code that reads `grid="D"` earlier than that gets nothing on the fake data.

## 4. Three ways to read

```mermaid
flowchart LR
    S[("data/<br/>one version")] --> R["read(table)<br/>a whole table,<br/>everything visible"]
    S --> P["DataPortal<br/>prices, statements, features<br/>as known at a moment"]
    S --> Q["QuantBook<br/>QuantConnect style:<br/>history, add_equity"]
```

| Door | Use it for | Sees the future? |
|---|---|---|
| `read("table", ...)` | A quick look at a whole table, filtered by date | Yes: everything in the version |
| `DataPortal(store)` | Prices adjusted for splits and dividends, the latest statements, the features of one day | Only if you leave `as_of` empty; `.at(day)` moves the clock |
| `QuantBook()` | The same calls a strategy makes, if you know QuantConnect | Not after you set a start date |

Seeing the future is fine in a notebook when you compute what *happened afterwards* (the returns you score a signal against). It is never fine for the inputs of a signal. The rule and why: [Point in time](../how-it-works/3-point-in-time.md).

### read: a whole table

```python
from quantlab.research.read import read

px = read("prices_daily", columns=["sid", "date", "close", "volume"], first="2024-12-30")
print(px.head(4))
```

```text
   sid       date       close      volume
0    1 2024-12-30  383.106647   2874933.0
1    1 2024-12-31  384.507742   4592790.0
2    2 2024-12-30  441.195696  18590916.0
3    2 2024-12-31  442.470031   4976300.0
```

`first` and `last` filter on the table's date column; `where` adds any SQL condition. Prices come back exactly as stored, **not adjusted** for splits and dividends: to compute returns, use `DataPortal.prices` below.

Every stock is a `sid`, a number that never changes; tickers change over time. Turn tickers into sids with `portal.sids([...])` and back with `portal.symbols([...])`.

### DataPortal: prices, features, statements

A price chart of one company against SPY in 2024 (on the fake data the companies are called `C005`, `C006`…; on the real data use real tickers):

```python
from datetime import date

from quantlab.data.portal import DataPortal

portal = DataPortal(store)                                   # as_of=None: everything, for research only
sids = portal.sids(["SPY", "C005"])
close = portal.prices(sids.tolist(), first=date(2024, 1, 2), last=date(2024, 12, 31))["close"].unstack("sid")
close.columns = portal.symbols(close.columns).tolist()
growth = close / close.iloc[0]                               # $1 on Jan 2, adjusted for splits and dividends
growth.plot(title="Growth of $1 in 2024")                     # draws the chart in the notebook
print(growth.resample("QE").last().round(3))
```

```text
              SPY   C005
date
2024-03-31  1.138  1.022
2024-06-30  1.116  0.894
2024-09-30  1.168  0.957
2024-12-31  1.248  1.177
```

Now move the clock. `portal.at(day)` is a portal for 00:00 on that day, before the open, so it sees data up to the previous close; it shares the cache, so it is cheap. The features of one grading day, largest companies first:

```python
day = portal.at(date(2024, 12, 2))
print(day.visible_through)                                   # the last close it can see
f = day.features(names=["log_cap", "rsi_14", "ma_200"], grid="M")
print(f[["symbol", "price", "log_cap", "rsi_14", "ma_200"]].sort_values("log_cap", ascending=False).head(5).round(3))
```

```text
2024-11-29
    symbol    price  log_cap  rsi_14  ma_200
sid
9     NEWN  125.558   25.942  34.114  -0.108
59    C059   12.920   25.560  56.520   0.068
45    C045  286.226   25.466  46.371   0.182
55    C055  128.424   25.369  52.081   0.029
82    C082  134.134   25.238  43.092   0.059
```

`features()` returns only stocks in the platform's stock pool (pass `only_universe=False` for every candidate) and always adds the base columns (`symbol`, `price`, `market_cap`, `adv_60d`, `universe_rank`…). `ma_200` is the price's distance from its 200-day average, not the average itself.

The latest three quarters of one company, as known that morning:

```python
q = day.statements([int(sids["C005"])], last=3, columns=["revenue", "net_income"])
print(q[["period_end", "known_date", "q", "revenue", "net_income"]])
```

```text
  period_end known_date  q       revenue    net_income
0 2024-09-30 2024-10-28  0  4.076165e+08  1.197903e+07
1 2024-06-30 2024-07-26  1  3.980681e+08  1.348961e+07
2 2024-03-31 2024-05-06  2  4.120095e+08  1.209138e+07
```

`q = 0` is the newest quarter that was published (`known_date`) before the portal's moment. Amounts are in the company's reporting currency here; the features convert them to USD.

### QuantBook: the QuantConnect way

```python
from AlgorithmImports import *

qb = QuantBook()                                 # opens the current version, clock after the last close
spy = qb.add_equity("SPY").symbol
print(qb.history(spy, 2, Resolution.DAILY))
qb.set_start_date(2021, 6, 30)                   # move "now" to just after this day's close
print(qb.history(spy, 2, Resolution.DAILY))
```

```text
                                  open        high  ...       close     volume
symbol time                                         ...
SPY    2024-12-30 16:00:00  381.329067  384.502791  ...  383.106647  2874933.0
       2024-12-31 16:00:00  381.883137  385.199562  ...  384.507742  4592790.0
…
SPY    2021-06-29 16:00:00  267.749669  268.446978  ...  265.385225   8110554.0
       2021-06-30 16:00:00  266.160471  268.684936  ...  267.176810  11190840.0
```

`qb.history` is the same code a strategy's `self.history` runs, so a snippet you try here behaves the same in a backtest. `qb.portal` is the `DataPortal` underneath.

## 5. Save a table of your own

Data from somewhere else (news, another API, a table you computed) goes in `data/mine/<name>.parquet`. It is yours: nothing syncs it, cleans it or puts it in git. Save it with `save` from `quantlab/data/mine.py`, which checks the columns first:

```python
from datetime import date

import pandas as pd

from quantlab.core.settings import load
from quantlab.data.mine import save

sids = portal.sids(["C005", "C006"])
news = pd.DataFrame({
    "date": ["2024-12-02", "2024-12-03"],        # the day each row is about
    "sid": [sids["C005"], sids["C006"]],
    "sentiment": [0.8, -0.4],
})
save("news_sentiment", news, load().data_root)
print(portal.at(date(2024, 12, 3)).mine("news_sentiment"))
print(portal.at(date(2024, 12, 4)).mine("news_sentiment"))
```

```text
        date  sid  sentiment
0 2024-12-02    5        0.8
        date  sid  sentiment
0 2024-12-02    5        0.8
1 2024-12-03    6       -0.4
```

On the morning of December 3 the row about December 3 is not visible yet: without a `known_date` column a row counts as known after the close of its `date`, like a price. Add `known_date` when the data arrived later than the day it describes. The columns, and the mistake that leaks the future: [Your own data follows the same rule](../how-it-works/3-point-in-time.md#your-own-data-follows-the-same-rule).

A strategy reads the same table with `self.mine("news_sentiment")`. List your tables with:

```bash
uv run ql admin data mine
```

```text
…/data/mine:
  news_sentiment: 2 rows, 2024-12-02 to 2024-12-03, columns date, sid, sentiment
```

> [!WARNING]
> `data/mine/` stays on your laptop. A backtest that reads it works for you, but nobody else, and not the daily pipeline, has the table.

## If something goes wrong

- **`No table prices; available: [...]`**: `read` takes the table names `ql admin store info` prints (`prices_daily`, not `prices`).
- **`These features are not in the features table: [...]`**: a misspelled feature, or one that isn't registered yet. The **Features** page lists the real names.
- **`features()` returns an empty table**: that day is not in the grid you asked for (`grid="D"` vs `"M"`), or not visible yet at the portal's moment.
- **A sudden −50% or −90% in a price series**: you used `read("prices_daily")`, which is not adjusted for splits. Use `portal.prices(...)`.
- **`Table name 'News' is not allowed`**: `data/mine/` names are lowercase letters, digits and underscores, starting with a letter.
- **`data/mine/ has no news_sentiment`**: the portal reads `data/mine/` of the data directory it was opened on. Check `load().data_root` is the one you saved to.

## Next

[Write and backtest your first strategy](3-first-strategy.md): turn an idea into a strategy folder and run it.
