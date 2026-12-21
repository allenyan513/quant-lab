# Paper trading

Paper trading runs a strategy forward, one trading day at a time, on simulated money, on your laptop. It keeps one account: cash, positions and the orders waiting for the next open. Nothing real is bought or sold. This page shows how a node works, what happens when the code changes or the node restarts, and where every day is kept. The same node on an IBKR paper account: [Live trading](13-live-trading.md).

> [!NOTE]
> Until 2026-12-07 the daily pipeline could also paper trade in the cloud (`paper_trade` in `config.json`, `ql admin paper enable/list/run`). That path was removed; a `config.json` that still has `paper_trade` is refused with a note to delete the key.

## ql paper nodes

```mermaid
flowchart LR
    S["ql paper start rsi_dip"] --> N["node: a background Python process<br/>that keeps the strategy in memory"]
    N -->|"first tick, at once"| A["account a1 opens<br/>first orders placed"]
    N -->|every 10 min| T["tick: newest data?<br/>move the strategy one day forward<br/>for every day not stored yet"]
    T --> F["data/paper/rsi_dip/<br/>a1/&lt;day&gt;.json, report.html"]
    T --> N
```

| Command | What it does |
|---|---|
| `ql paper start <name> [--every 10m]` | Starts the node in the background and waits for its first tick, so a strategy that fails says so at once. A second `start` while it runs does nothing |
| `ql paper list` | Every node: `running` (heartbeat fresh), `stopped`, `failed` (its strategy failed), `crashed` (killed or the laptop restarted); and its account |
| `ql paper logs <name> [-n 30]` | The node's log: one line per tick, and any error |
| `ql paper stop <name>` | Stop it after the tick in progress; the account stays |
| `ql autostart on` | The nodes come back by themselves after the laptop restarts: [below](#the-nodes-come-back-after-a-restart) |

A node is one long-lived process that **keeps the strategy in memory**, the way QuantConnect keeps a live algorithm (since 2026-12-20; before that every tick replayed the strategy from its segment's first day in a child process). Between two days it holds the strategy and the account and lets go of the data it read, about 350 MB in all. The node's files sit next to the account in `data/paper/<name>/`: `node.json` (its process, heartbeat, last tick, why it failed), `node.log`, `report.html`. The code: `quantlab/live/node.py`.

## The node keeps the data up to date

A node needs each day's closing data to trade that day. Since 2026-12-21 it gets it itself: at every wake-up it looks whether the data ends before the last close, and if so does what `ql data update` does (`follow()` in `quantlab/live/node.py`, over `catch_up()` in `quantlab/jobs/setup.py`), then trades the day it brought. Half an hour after the close is the earliest the data source is asked.

| What happens | What the node does |
|---|---|
| The data is at the last close | Nothing: the source is not asked |
| The source doesn't have the close yet | Says so in `node.log`, asks again 30 minutes later |
| A data check failed, the network is down, the key is missing | The same: said, asked again in 30 minutes; the node goes on with the data it has |
| Another node, or your own `ql data update`, is updating | Waits: one writer at a time (the data lock), the others find it done |
| No data loaded, a first load stopped midway, the fake data | Left alone: `ql data update` asks you before those |

Suspect values are left out as in any update ([Suspect values are left out](4-daily-pipeline.md#suspect-values-are-left-out)); looking at them with `ql data review` stays optional. With a master copy in a bucket the node writes the master, as `ql data update` on that laptop does.

## The nodes come back after a restart

A node is a process: when the laptop restarts, or something kills it, it is gone, and `ql paper list` shows `crashed`. `ql paper start` carries the account on; with autostart nobody has to (since 2026-12-21):

```bash
uv run ql autostart on     # one switch for this laptop, paper and live nodes alike
uv run ql autostart        # is it on, and which nodes it covers
uv run ql autostart off
```

At login, and every 10 minutes after, the system runs `python -m quantlab.live.node resume` (`resume()` in `quantlab/live/node.py`):

| The node | What happens |
|---|---|
| `crashed`: it has a process recorded and no heartbeat | Started again as it was started: the same interval, and `--send` for a live node that had it. The account carries on in a new segment (`restarted`) |
| `stopped` with `ql paper stop`, or `failed` (its strategy raised) | Left alone |
| `running` | Left alone |

On macOS the switch writes a launchd agent, `~/Library/LaunchAgents/com.quantlab.nodes.plist`, with this laptop's repository folder, data directory and settings file in it (`quantlab/live/autostart.py`); run `ql autostart on` again after moving any of them. What it started is in `data/autostart.log`. On another system `ql autostart on` prints the one line to give to your own scheduler (cron, a systemd user timer, Task Scheduler).

It needs two things from the machine. A **logged-in user**: the agent starts at login, not at boot, so a machine left alone needs automatic login. And a laptop that is **awake**: a sleeping laptop runs nothing, and the nodes catch up, day by day, when it wakes.

## One account per strategy

```mermaid
flowchart LR
    C["ql paper start &lt;name&gt;"] --> N1["first tick:<br/>account a1 opens<br/>with set_cash"]
    N1 --> N2["each new trading day:<br/>one more day stored"]
    N2 -->|"code changes,<br/>or the node restarts"| S["a new segment:<br/>same account,<br/>same cash and positions"]
    S --> N2
```

There is exactly one running account per strategy. Starting cash comes from `set_cash` in the code (the engine's default is $100,000).

| You do | What happens |
|---|---|
| `ql paper start <name>` the first time | Account `a1` opens and stores its first orders |
| Change the strategy's code or its `parameters` | The account goes on; the node starts the new code at its next tick, as a new **segment** |
| `ql paper stop <name>`, later `ql paper start <name>` | The same account carries on in a new segment, trading the days it missed one by one |

## A tick: one day forward for each new day

```mermaid
sequenceDiagram
    participant N as Node tick
    participant S as Strategy in memory<br/>(a LiveSession)
    participant L as data/paper/
    N->>N: T = the last day with data
    loop every day up to T that is not stored yet
        N->>S: advance: the day's open, its events, its close,<br/>then the next day's events before its open
        S-->>N: cash, positions, the fills at that open,<br/>the orders waiting for the next open
        N->>L: write that day, once
    end
```

The strategy trades the same days a backtest would, with the same code (`LiveSession` in `quantlab/engine/api.py`, see [The engine](5-engine.md#a-live-session)):

- **The same fills as a backtest.** An order placed before an open fills at that open, with the same slippage and fees (`quantlab/engine/brokerage.py`, unchanged). See [The engine](5-engine.md#how-an-order-fills).
- **Each day is split at its open.** When the data reaches day `T`, the strategy runs `T` from its open (the waiting orders fill) to its close, then the events of the next day before 09:30. What those order waits for the next open: they are the account's "next open" orders.
- **Nothing is lost between days.** A counter, the month it last rebalanced, a trained model: whatever the strategy keeps in memory is still there the next day, with no code for it. So an account stores, day by day, what a backtest of the same days gives (`tests/engine/test_paper.py`).
- **The algorithm sees `live_mode` true.** Training a model inside the strategy is allowed; it trains when its schedule says, as a backtest would.

Each day is written **once** and never changed. If days were missed (the laptop slept), the tick trades them one by one, in order, the same way.

## A new segment: the strategy starts again

A segment is one start of the strategy. Three things start one, and `index.json` and the report say which:

| Reason | When |
|---|---|
| `new account` | The first `ql paper start` |
| `code changed` | A tick finds another **code fingerprint** (the folder's code and data files and its `parameters`, not comments: [Strategies are folders](6-strategies.md#the-code-fingerprint)) than the one it runs. The node starts the new code itself; no restart needed |
| `restarted` | The node was stopped, crashed or the laptop restarted, and `ql paper start` (or autostart) started it again |

```mermaid
timeline
    title Account a1
    Segment 1 (new account) : 2026-11-02 opens with set_cash : … one day stored per trading day
    Segment 2 (code changed) : starts from the account of the last stored day : warm-up, then it trades from the next open
```

A new segment on an existing account works as a QuantConnect redeploy does:

1. the old segment ends at the last stored day;
2. the account comes in as that day left it: cash, positions, and the orders waiting for the next open (the cash `set_cash` gives is not used);
3. `initialize` runs, then the warm-up: `set_warm_up`'s days and the next day's events before the open, where orders are refused, so the orders already waiting are not placed twice;
4. from that open on it trades.

> [!IMPORTANT]
> What the strategy kept **in memory** is gone after a restart or a code change: the account is kept, the strategy starts fresh. It rebuilds what it can from `set_warm_up` and from its object store (`data/paper/<name>/<account>/objects/`, which lives on). This is the one place an account can differ from a backtest of the same days.

A segment recorded before 2026-12-03 has its fingerprint in the old format, which can't be compared: a start on one counts as `restarted`, not as a code change nobody made.

> [!WARNING]
> The new segment keeps every position it inherits. Code that only ever changes the stocks it picks (for example with `EqualWeightingPortfolioConstructionModel`, which emits targets only for its own insights) never sells a holding it doesn't know about. To clear them, liquidate on the first day: `self.liquidate()` in a scheduled event.

## When something fails

| What | The node |
|---|---|
| The strategy raises, can't be loaded, its folder is gone, or it calls `quit()` | Stops, and shows `failed` with the reason in `ql paper list`, `ql paper logs` and `ql doctor`, as QuantConnect stops an algorithm on a runtime error. No stored day changes. Fix the strategy, then `ql paper start` |
| Anything else (the data copy can't be read, a full disk) | Logs it and tries again at the next tick, from the stored account |
| QuantLab itself was updated | Keeps running the engine it started with; its log says so. Stop and start the node to use the new one |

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
| `paper/<strategy>/index.json` | Every account: id, start, end, status, starting cash, its segments (start, end, the day it took over from, why it started, code fingerprint, parameters, commit) | Each tick that stores a day or starts a segment |
| `paper/<strategy>/<account>/index.json` | One row per day (cash, equity, SPY, fills, fees, dividends, value traded, log lines), totals, and the statistics and charts so far (computed with the same code as a backtest's) | Each tick that stores a day |
| `paper/<strategy>/<account>/<day>.json` | One trading day: cash, holdings, equity, positions (with weight and the day each was first held), the fills at that open, the orders placed for the next open, every order waiting for it (what a restart resumes from), that day's log, and the code, engine and data versions | Never: written once |
| `paper/<strategy>/<account>/objects/` | The strategy's object store | When the strategy saves to it |
| `paper/<strategy>/<account>/runs/s<n>/` | Segment n's run directory, as a backtest's: `log.txt`, `insights/`, and `run.json` once it ends | While the segment runs |

An account's first file is the day before its first trading day: the starting cash and the first orders. Day files written before 2026-12-20 (format 1, from the replays) also carry `drift` and `backfilled`; such an account carries on as it is.

## The report

A paper account and a backtest are the same engine and the same statistics, so an account's `report.html` is the same page as a backtest's (`quantlab/engine/report.py`): the headline numbers, equity against SPY, drawdown, the statistics table, the positions now and the last fills. On top comes the list of segments. A node rewrites it after every tick, in `data/paper/<name>/report.html`; it opens in any browser with nothing running.

## Try it before you start a node

```bash
uv run ql admin paper try my_idea --from 2026-10-01
```

It runs the strategy from that day up to the next open, under the paper rules, and stores nothing: you see the equity, the number of fills and the orders it would place next.

## Where it lives in the code

| File | What |
|---|---|
| `quantlab/live/node.py` | The node: the loop that holds the trader, its ticks, the state file, the log |
| `quantlab/live/paper.py` | `Trader`: the strategy's session, accounts, segments, the files (the commands: `quantlab/cli/paper.py`) |
| `quantlab/engine/api.py`, `quantlab/engine/paper.py` | The engine side: `LiveSession` (a strategy moved a day at a time), `PaperBroker` (starts from an inherited account, keeps each day's positions) and the account's state |
| `quantlab/engine/report.py` | The account's `report.html` (`write_paper`) |
| `tests/engine/test_paper.py`, `tests/engine/test_paper_nodes.py` | Days, catching up, the account against its backtest, a restart, a code change, a failing strategy; nodes, and a node updating the data |
| `quantlab/live/autostart.py`, `quantlab/cli/autostart.py`, `tests/engine/test_autostart.py` | `ql autostart`: the launchd agent, and which nodes come back |
