# Point in time

Every read in QuantLab returns only rows that were knowable at the moment you ask about. That one rule is why a backtest of 2021 cannot use a number published in 2022, even by accident.

## Why it matters

A quarterly report describes a quarter that has already ended, but nobody could trade on it until it was published, weeks later. A backtest that uses the numbers from the quarter's end looks brilliant and is fiction. So every row carries two dates:

| Column | Means | Example: a quarterly statement |
|---|---|---|
| `date` (for statements: `period_end`) | What the row is about | 2024-03-31, the quarter's last day |
| `known_date` | The day it became knowable | 2024-04-25, the day it was published |

Prices are simpler: a day's close is known at that day's close, so for prices `known_date` is the same day.

## The rule

```mermaid
flowchart LR
    Q["2024-03-31<br/>quarter ends<br/>(period_end)"] --> W["weeks of<br/>nothing new"] --> K["2024-04-25<br/>published<br/>(known_date)"] --> A["after that day's close<br/>reads return<br/>this quarter"]
```

Every `DataPortal` carries a "now", called `as_of`, in US Eastern time. From it the portal works out `visible_through`, the last trading day that has already closed, and returns only rows with `known_date <= visible_through`. Until then, a read returns the previous quarter: exactly what a trader saw at the time.

| `as_of` you pass | `visible_through` | Why |
|---|---|---|
| `date(2024, 4, 25)` | 2024-04-24 | A date means 00:00, before the open |
| `datetime(2024, 4, 25, 15, 0)` | 2024-04-24 | The day hasn't closed yet |
| `datetime(2024, 4, 25, 16, 30)` | 2024-04-25 | After the 16:00 close (13:00 on half days) |
| `None` | the last day of data | Everything, the future included: for research only |

> [!NOTE]
> `known_date` is a day, not a minute. A statement published after the close on a day counts as known at that day's close. For a strategy that reads once a day after the close this is exact; just don't build anything that depends on the minutes between 16:00 and the release.

## Try it

This works on any data directory: it takes the newest quarter of one company and reads it the day before and the day after it was published.

```python
from quantlab.data.portal import DataPortal
from quantlab.research.read import open_store

base = DataPortal(open_store())                  # as_of=None: sees everything, the future included
sid = int(base.securities().query("security_type == 'common'").index[0])
latest = base.statements([sid], last=1).iloc[0]  # its newest quarter
known = latest["known_date"].date()

before = base.at(known).statements([sid], last=1)                          # 00:00 on the day it became known
after = base.at(base.session_offset(known, 1)).statements([sid], last=1)   # the next trading day
print(base.symbols([sid]).iloc[0], "quarter", latest["period_end"].date(), "known", known)
print("before:", before["period_end"].iloc[0].date(), "  after:", after["period_end"].iloc[0].date())
```

On the fake test data it prints:

```text
C005 quarter 2024-09-30 known 2024-10-28
before: 2024-06-30   after: 2024-09-30
```

`base.at(day)` makes a portal for another moment that shares the same cache, so moving the clock is cheap.

## Who moves the clock

```mermaid
flowchart TB
    S[(Store<br/>all versions of all rows)] --> B["base portal<br/>as_of = None"]
    B -->|".at(event time)"| E["Engine<br/>hands the algorithm a portal<br/>at each event's time"]
    B -->|".at(D)"| F["Feature library<br/>features for day D use<br/>data up to the D−1 close"]
    B -->|"as_of = None"| R["Research<br/>may read the future,<br/>only to score results"]
```

- **The engine** sets `as_of` to each event's time before it calls your code. Your algorithm never touches the store itself, so it can't see the future even if it tries.
- **The feature library** computes the features for day `D` with `portal.at(D)`: 00:00 on `D`, so only data up to the previous close. A strategy reading features on day `D` sees the same numbers the daily pipeline wrote.
- **Research** may use `as_of=None` to compute what happened afterwards (the "answers" a signal is scored against), never to compute the inputs.

## Statements can be corrected

A company sometimes restates a quarter. The store keeps every version of a statement, each with its own `known_date`, and a read takes the latest version visible at `as_of`. A backtest of 2022 sees the numbers as first published, not the corrected ones from 2023.

## What else a read leaves out

Values judged **wrong**, or left out by default as suspect (a person can put them back with `ql data review`): a price that day reads as blank, a market cap falls back to the day before, and a dividend is not there at all (not in `table("dividends")`, not paid by the engine, not in total-return adjustment). Details: [The daily pipeline](4-daily-pipeline.md#suspect-values-and-human-review).

## Your own data follows the same rule

A table you put in `data/mine/<name>.parquet` is read with `portal.mine(name)` in research and `self.mine(name)` in a strategy, with the same filter. Its columns:

| Column | Required | Meaning |
|---|---|---|
| `date` | yes | The day the row is about |
| `known_date` | no | The day it became known. Without it, a row counts as known after the close of its `date` |
| `sid` | for per-stock data | Which security. Turn tickers into sids with `portal.sids(["AAPL", ...])` |

> [!WARNING]
> Get `known_date` wrong and your backtest peeks at the future without any error. A news item published after Monday's close has `date` Monday; a quarter ending March 31 and published April 20 has `date` March 31 and `known_date` April 20.

## Rules for your code

> [!IMPORTANT]
> Read data only through `DataPortal`, or `self.features`, `self.history` and `self.mine` inside a strategy. Never `Store.read` or a Parquet file directly in features, models or strategies, and never hand an `as_of=None` portal to them.

## Where it lives in the code

| File | What is there |
|---|---|
| `quantlab/data/portal.py` | `DataPortal`: `as_of`, `visible_through`, every read |
| `quantlab/data/mine.py` | Your own tables and their conventions |
| `tests/core/test_portal.py` | The tests that pin these rules down |
