# Paper trading

Paper trading runs a strategy forward, one trading day at a time, on simulated money, on your laptop. It keeps one account: cash, positions and the orders waiting for the next open. Nothing real is bought or sold. This page shows how a node works, what happens when the code changes, and where every day is kept. To place the same positions on an IBKR paper account through IB Gateway: [Live trading](13-live-trading.md).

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

A tick runs in a child process, so the memory a replay takes is returned when it ends, and `main.py` is read fresh each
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
| `ql paper stop <name>`, later `ql paper start <name>` | The same account carries on, filling the days it missed |

## A tick: replay the segment

```mermaid
sequenceDiagram
    participant N as Node tick
    participant L as data/paper/
    participant E as Engine (paper mode)
    N->>L: read the account and its stored days
    N->>E: replay the segment, from its first day to D
    Note over E: same fill rules as a backtest,<br/>on D only the events before the open
    E-->>N: every day's cash, positions, fills, orders
    N->>N: compare stored days with the replay (drift)
    N->>L: write the new day(s), once each
```

A tick works on `D`, the trading day after the newest data, and `T`, the day that just closed. The engine **replays the current segment** from its first day up to `D`, in paper mode (`quantlab/engine/paper.py`):

- **The same fills as a backtest.** An order placed before an open fills at that open, with the same slippage and fees (`quantlab/engine/brokerage.py`, unchanged). See [The engine](5-engine.md#how-an-order-fills).
- **D stops at its open.** On `D`, which the data doesn't reach yet, only the events before 09:30 run. What they order is what fills at `D`'s open: those are the account's "next open" orders.
- **The algorithm sees `live_mode` true**, as in daily production. Training a model inside the strategy is allowed (unlike single-day live mode): the replay retrains as a backtest would, so such a strategy's ticks take longer.

Why replay instead of restarting from yesterday's account? Many strategies keep things in memory between days (a rebalance counter, the last selection, a trained model). A replay rebuilds all of it the same way every time; a restart would lose it. A segment is at most as long as the time since the code last changed, so a replay stays short.

Each day not stored yet is then written **once** and never changed. If days were missed (the laptop was off), the same replay fills them in (marked "backfilled").

> [!NOTE]
> A day that is already stored is never rewritten. If a replay gives a different equity for a stored day (a corrected price, a changed engine), the new day is marked with **drift**, and the account continues from the replay.

## A code change: a new segment

```mermaid
timeline
    title Account a1
    Segment 1 (code A) : 2026-11-02 opens with set_cash : … one day stored per trading day
    Segment 2 (code B) : the day after B is saved : starts from the account of the last stored day : … one day per trading day
```

Each tick compares the strategy's **code fingerprint** (its folder's code and data files and its `parameters`, not comments: [Strategies are folders](6-strategies.md#the-code-fingerprint)) with the one the running segment started with. When it differs:

1. the old segment ends at the last stored day;
2. a new segment starts the next trading day, from that day's cash and positions (the cash `set_cash` gives is not used);
3. the new code's `initialize` runs, then it trades from that open.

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
| `paper/<strategy>/<account>/index.json` | One row per day (cash, equity, SPY, fills, fees, dividends, value traded, log lines, drift), totals, and the statistics and charts so far (computed with the same code as a backtest's) | Each tick that stores a day |
| `paper/<strategy>/<account>/<day>.json` | One trading day: cash, holdings, equity, positions (with weight and the day each was first held), the fills at that open, the orders placed for the next open, that day's log, and the code, engine and data versions | Never: written once |

An account's first file is the day before its first trading day: the starting cash and the first orders. A tick that fails (the strategy raises) changes no stored day: the error goes to `node.log`, and the next tick tries again.

## The report

A paper account and a backtest are the same engine and the same statistics, so an account's `report.html` is the same page as a backtest's (`quantlab/engine/report.py`): the headline numbers, equity against SPY, drawdown, the statistics table, the positions now and the last fills. On top comes the list of segments. A node rewrites it after every tick, in `data/paper/<name>/report.html`; it opens in any browser with nothing running.

## Try it before you start a node

```bash
uv run ql admin paper try my_idea --from 2026-10-01
```

It replays the strategy from that day up to the next open, under the paper rules, and stores nothing: you see the equity, the number of fills and the orders it would place next.

## Where it lives in the code

| File | What |
|---|---|
| `quantlab/live/node.py` | The node: ticks, the lock, the state file, the log |
| `quantlab/live/paper.py` | Accounts, segments, one tick's step, the files (the commands: `quantlab/cli/paper.py`) |
| `quantlab/engine/paper.py` | The engine side: `PaperBroker` (starts from an inherited account, keeps each day's positions) and the state one replay returns |
| `quantlab/engine/report.py` | The account's `report.html` (`write_paper`) |
| `tests/engine/test_paper.py`, `tests/engine/test_paper_nodes.py` | Days, backfill, a code change, drift, a failing strategy; nodes |
