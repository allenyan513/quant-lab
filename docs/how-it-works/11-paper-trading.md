# Paper trading

Paper trading runs a strategy forward, one trading day at a time, on simulated money, on your laptop. It keeps one account: cash, positions and the orders waiting for the next open. Nothing real is bought or sold. This page shows how a node works, what happens when the code changes, and where every day is kept.

> [!NOTE]
> Until 2026-12-07 the daily pipeline could also paper trade in the cloud (`paper_trade` in `config.json`, `ql admin paper enable/list/run`). That path was removed; a `config.json` that still has `paper_trade` is refused with a note to delete the key.

## ql paper nodes

```mermaid
flowchart LR
    S["ql paper start rsi_dip"] -->|first tick now| A["account a1 opens<br/>first orders placed"]
    S --> N["node: a background<br/>Python process"]
    N -->|every 10 min| T["tick, in a child process:<br/>newest data? trade every<br/>day not stored yet"]
    T --> F["data/paper/rsi_dip/<br/>a1/&lt;day&gt;.json, report.html"]
    T --> N
```

| Command | What it does |
|---|---|
| `ql paper start <name> [--every 10m]` | One tick now (so a strategy that fails says so at once, and no node starts), then the node in the background. A second `start` while it runs does nothing |
| `ql paper list` | Every node: `running` (heartbeat fresh), `crashed` (killed or the laptop restarted), `stopped`; and its account |
| `ql paper logs <name> [-n 30]` | The node's log: one line per tick, and any error |
| `ql paper stop <name>` | Stop it after the tick in progress; the account stays |

A tick runs in a child process, so the memory a run takes is returned when it ends, and `main.py` is read fresh each
time. A tick takes a lock: one per strategy at a time. The node's files sit next to the account in `data/paper/<name>/`:
`node.json` (its process, heartbeat, last tick), `node.log`, `lock` while a tick runs, `report.html`. The code:
`quantlab/live/node.py`.

## One account per strategy

```mermaid
flowchart LR
    C["ql paper start &lt;name&gt;"] --> N1["first tick:<br/>account a1 opens<br/>with set_cash"]
    N1 --> N2["each new trading day:<br/>one more day stored"]
    N2 -->|code changes| S["a new segment:<br/>same account,<br/>same cash and positions"]
    S --> N2
```

There is exactly one running account per strategy. Starting cash comes from `set_cash` in the code (the engine's default is $100,000).

| You do | What happens |
|---|---|
| `ql paper start <name>` the first time | Account `a1` opens and stores its first orders |
| Change the strategy's code or its `parameters` | The account goes on; a new **segment** starts the next day |
| `ql paper stop <name>`, later `ql paper start <name>` | The same account carries on; the days it missed are written, with nothing new traded on them |

## A tick: one live run

```mermaid
sequenceDiagram
    participant N as Node tick
    participant L as data/paper/
    participant E as Engine (live_run)
    N->>L: read the last stored day: cash, positions, orders for the next open
    N->>E: start the strategy fresh from that account
    Note over E: warm-up (orders refused), live at T's open:<br/>the orders left fill, T's close,<br/>D's events before its open
    E-->>N: each new day's cash, positions, fills; D's orders
    N->>L: write the new day(s), once each
```

A tick works on `D`, the trading day after the newest data, and `T`, the day that just closed. Since 2026-12-20 it runs the strategy the way QuantConnect restarts a live algorithm (`live_run`, see [The engine](5-engine.md#a-live-run)):

- **It starts from the account, not from the first day.** The strategy's `initialize` runs, then the account is the one in the last stored day: cash, positions and the orders it left for the next open. Nothing is replayed.
- **It rebuilds its state with a warm-up and its object store.** The days `set_warm_up` asks for run first with orders refused; `on_warmup_finished` runs at `T`'s open. `self.object_store` is the account's own folder (`data/paper/<strategy>/<account>/objects/`) and is still there the next night.
- **The same fills as a backtest.** The orders left fill at `T`'s open with the same slippage and fees (`quantlab/engine/brokerage.py`). See [The engine](5-engine.md#how-an-order-fills).
- **D stops at its open.** On `D`, which the data doesn't reach yet, only the events before 09:30 run. What they order is what fills at `D`'s open.
- **The algorithm sees `live_mode` true.** Training a model inside the strategy is allowed (unlike single-day live mode).

> [!WARNING]
> A strategy that keeps things in memory between days (a rebalance counter, "did I rebalance this month", the last selection) loses them every night unless it warms up long enough to rebuild them, or saves them in `self.object_store` and reads them back in `initialize`. Until 2026-12-20 every night replayed the account from its first day instead, which hid this; a live broker doesn't replay, so paper trading no longer does either.

Each new day is written **once** and never changed. If days were missed (the laptop was off), the next tick writes them too, marked "backfilled": the orders left fill at the next open and each close marks the account, but the strategy places nothing on those days (it warms up through them), as a live algorithm that was down places nothing.

## A code change: a new segment

```mermaid
timeline
    title Account a1
    Segment 1 (code A) : 2026-11-02 opens with set_cash : … one day stored per trading day
    Segment 2 (code B) : the day after B is saved : starts from the account of the last stored day : … one day per trading day
```

Each tick compares the strategy's **code fingerprint** (its folder's code and data files and its `parameters`, not comments: [Strategies are folders](6-strategies.md#the-code-fingerprint)) with the one the running segment started with. When it differs:

1. the old segment ends at the last stored day;
2. a new segment starts the next trading day. It is only a record: every night starts from the last day's account anyway (the cash `set_cash` gives is not used);
3. the new code runs from that night on, its object store kept.

A segment started before 2026-12-03 recorded its fingerprint the old way. The first tick after that records the new one and the segment goes on: there is nothing to compare it with, so it isn't treated as a change.

> [!WARNING]
> The new segment keeps every position it inherits. Code that only ever changes the stocks it picks (for example with `EqualWeightingPortfolioConstructionModel`, which emits targets only for its own insights) never sells a holding it doesn't know about. To clear them, liquidate on the first day: `self.liquidate()` in a scheduled event.

## Where it is kept

```mermaid
flowchart TB
    A["data/paper/&lt;strategy&gt;/index.json<br/>accounts and their segments"] --> I["data/paper/&lt;strategy&gt;/a1/index.json<br/>one row per day, totals, statistics"]
    I --> D1["data/paper/&lt;strategy&gt;/a1/2026-12-30.json"]
    I --> D2["data/paper/&lt;strategy&gt;/a1/2026-12-31.json<br/>written once"]
```

All on your laptop, in the data directory; never uploaded (`quantlab/live/paper.py`):

| File | Holds | Changes |
|---|---|---|
| `paper/<strategy>/index.json` | Every account: id, start, end, status, starting cash, its segments (start, end, the day it took over from, code fingerprint, parameters, commit) | Each tick that stores a day |
| `paper/<strategy>/<account>/index.json` | One row per day (cash, equity, SPY, fills, fees, dividends, value traded, log lines), totals, and the statistics and charts so far (computed with the same code as a backtest's) | Each tick that stores a day |
| `paper/<strategy>/<account>/<day>.json` | One trading day: cash, holdings, equity, positions (with weight and the day each was first held), the fills at that open, the orders placed for the next open, that day's log, the next order id, and the code, engine and data versions. Format 2 since 2026-12-20; older days (format 1, from replays) also have `drift` | Never: written once |
| `paper/<strategy>/<account>/objects/` | The strategy's object store | Whenever the strategy saves to it |

An account's first file is the day before its first trading day: the starting cash and the first orders. A tick that fails (the strategy raises) changes no stored day: the error goes to `node.log`, and the next tick tries again.

## The report

A paper account and a backtest are the same engine and the same statistics, so an account's `report.html` is the same page as a backtest's (`quantlab/engine/report.py`): the headline numbers, equity against SPY, drawdown, the statistics table, the positions now and the last fills. On top comes the list of segments. A node rewrites it after every tick, in `data/paper/<name>/report.html`; it opens in any browser with nothing running.

## Try it before you start a node

```bash
uv run ql admin paper try my_idea --from 2026-10-01
```

It runs the strategy from that day up to the next open, as a backtest under the paper rules, and stores nothing: you see the equity, the number of fills and the orders it would place next.

## Where it lives in the code

| File | What |
|---|---|
| `quantlab/live/node.py` | The node: ticks, the lock, the state file, the log |
| `quantlab/live/paper.py` | Accounts, segments, one tick's step, the files (the commands: `quantlab/cli/paper.py`) |
| `quantlab/engine/paper.py` | The engine side: `PaperBroker` (starts from an account with its open orders, keeps each day's positions) and the state one run returns; `live_run` is in `quantlab/engine/api.py` |
| `quantlab/engine/report.py` | The account's `report.html` (`write_paper`) |
| `tests/engine/test_paper.py`, `tests/engine/test_paper_nodes.py` | Days, missed days, a code change, the object store, a format 1 day, a failing strategy; nodes |
