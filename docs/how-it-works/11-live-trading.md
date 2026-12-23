# Live trading

Live trading runs a strategy forward, one trading day at a time, on your laptop, in a **node**: a Docker container whose process keeps the strategy in memory. A node trades on one **broker**: `sim` (the default), simulated money, where nothing real is bought or sold; or `ibkr`, your IBKR paper account, where the node sends the orders itself ([The IBKR broker](13-ibkr.md)). Either way it keeps one account: cash, positions and the orders waiting for the next open. This page shows how a node works, what happens when the code changes or the node restarts, and where every day is kept.

> [!NOTE]
> Until 2026-12-21 the simulated broker was its own command, `ql paper`, with its files in `data/paper/<name>/`, and an IBKR node's orders waited for `ql live send`. Now there is one command, the broker is `--broker`, the files are in `data/live/<name>/<broker>/`, and nothing reads the old folders.
>
> Until 2026-12-07 the daily pipeline could also paper trade in the cloud (`paper_trade` in `config.json`, `ql admin paper enable/list/run`). That path was removed; a `config.json` that still has `paper_trade` is refused with a note to delete the key.

## Nodes

```mermaid
flowchart LR
    S["ql live start rsi_dip"] --> N["node: a Docker container whose process<br/>keeps the strategy in memory"]
    N -->|"first tick, at once"| A["account a1 opens<br/>first orders placed"]
    N -->|every 10 min| T["tick: newest data?<br/>move the strategy one day forward<br/>for every day not stored yet"]
    T --> F["data/live/rsi_dip/sim/<br/>a1/&lt;day&gt;.json, report.html"]
    T --> N
```

| Command | What it does |
|---|---|
| `ql live start <name> [--broker sim\|ibkr] [--every 10m]` | Starts the node in [its container](#a-node-is-a-docker-container) and waits for its first tick, so a strategy that fails says so at once. A second `start` while it runs does nothing |
| `ql live list` | Every node: `running` (heartbeat fresh), `stopped`, `failed` (its strategy failed), `crashed` (its container died, or Docker is not running); its account, and the port of [its API](#ask-a-node-its-api) |
| `ql live logs <name> [-n 30] [--broker ...]` | The node's log: one line per tick, and any error. Its times are UTC (`2026-12-22T03:46:30Z`), like every time the node's files and API give |
| `ql live stop <name> [--broker ...]` | Stop it after the tick in progress and remove its container; the account stays. `--broker` is needed only when the strategy has a node on both |

To see a node work without waiting weeks for a trade, start `strategies/live_test`: every day it holds the 5 most sold-off of the 100 largest stocks, so it sends a few orders every day (10 at most) and never holds more than 5 names. It is for testing, not for making money: from 2026-01-01 to 2026-12-21 it lost 11% while SPY made 8%.

A node is one long-lived process that **keeps the strategy in memory**, the way QuantConnect keeps a live algorithm (since 2026-12-20; before that every tick replayed the strategy from its segment's first day in a child process). Between two days it holds the strategy and the account and lets go of the data it read, about 350 MB in all. The node's files sit next to the account in `data/live/<name>/<broker>/`: `node.json` (its process, heartbeat, last tick, why it failed), `node.log`, `report.html`. The code: `quantlab/live/node.py`.

## The data node writes the data, live nodes only read it

A node needs each day's closing data to trade that day. One container writes it, the **data node** (`ql-data`, `quantlab/live/data_node.py`), and every live node only reads (since 2026-12-22; for one day before that, each live node updated the data itself). `ql live start` starts the data node too when it is not running, and `ql data node start` starts it alone.

```mermaid
flowchart LR
    F["data source<br/>(FMP, your key)"] --> D["data node: ql-data<br/>the first load, then every trading day's<br/>update, checks and features"]
    D -->|writes| S[("data/")]
    S -->|"read only"| A["live node: ql-rsi_dip-sim"]
    S -->|"read only"| B["live node: ql-rsi_dip-ibkr"]
    A -->|writes| AA["data/live/rsi_dip/sim/"]
    B -->|writes| BB["data/live/rsi_dip/ibkr/"]
```

The data node does what `ql data update` does (`quantlab/jobs/setup.py`), with nobody running it:

| What happens | What the data node does |
|---|---|
| `ql data node start` with no data yet | Shows what the first load costs, asks, then loads in the background (`--years`, default 5). `ql data node logs` shows how far it is |
| A first load was stopped (the laptop restarted, `ql data node stop`) | Goes on where it stopped at its next start |
| A trading day, from 18:30 New York | Updates to that day's close, runs the checks, builds the features. Looked at every 10 minutes |
| The source doesn't have the close yet, a check failed, the network is down | Says so in its log (`data/node/node.log`) and tries again 30 minutes later |
| You run `ql data update` yourself | Fine: one writer at a time (the data lock), the other finds it done |
| The fake data | Left alone |

The closes are at the source from 16:30. The data node waits until 18:30 because the owner's cloud pipeline starts at 17:00 with the same FMP key, and the two at once would pass the key's limit (`UPDATE_AT` in `quantlab/live/data_node.py`).

| Command | What it does |
|---|---|
| `ql data node start [--years N] [--yes]` | Start it (`--years`, `--yes`: for the first load only) |
| `ql data node status` | Whether it runs, what it is doing, the day the data is at, the address of its page. `ql live list` says the same in a line |
| `ql data node logs [-n 30]` | Its log |
| `ql data node stop` | Stop it and remove its container. The data stays; live nodes trade nothing new until it runs again |

A live node looks at the data at every wake-up (`follow()` in `quantlab/live/node.py`). When the data is behind it says in `node.log` that it is waiting for the data node (and when the data node is not running, how to start it), shows `waiting for data` on its page, and trades nothing new until the day is there. It cannot write the data even by mistake: its container sees the data directory read-only.

Suspect values are left out as in any update ([Suspect values are left out](4-daily-pipeline.md#suspect-values-are-left-out)); looking at them stays optional, with `ql data review` or on the data node's page, below.

### The data node's page: what it is doing, and the review

The data node serves a page at `http://127.0.0.1:8700/` (since 2026-12-22; `ql data node status` prints the address, and if another program has 8700 it takes the next port down). It is the management page of the machine: it writes verdicts on the data, and only shows the live nodes. Starting and stopping a node stays on the command line (`ql live start`, `ql live stop`): a page that could start containers would need control of Docker, which is control of the machine, on a page with no sign-in (decided 2026-12-23).

- **The node**: the day the data is at, what it is doing, why it waits when an update did not work, the last update's checks, its log.
- **The live nodes** (since 2026-12-23; `view.every` in `quantlab/live/view.py`): every node on this machine in a line, on either broker: its state, the day it has traded through, its equity and return, how many orders wait for the next open, and what it is doing in a sentence (waiting for the data node, the strategy's error, when it was stopped, with the command to run). A running node's line links to its own page.
- **The review queue**: every suspect value the updates left out, the most traded stocks first, with tabs for the high priority ones and for each kind. It is the queue of `ql data review` ([Looking at what was left out](4-daily-pipeline.md#looking-at-what-was-left-out)).
- **The picked item**: the question to answer, what the rule saw, the raw closes and market caps three trading days each side with the days left out shaded, and what each answer does. **Real** puts the values back, **Wrong** keeps them out for good, **Not a stock** stops tracking the security, **Skip** leaves it out as it is. A note or a source can go with the verdict. **Undo** takes back a verdict just given: the item is left out by default again, with its reason.

A verdict goes to `reviews.csv` under the data lock and takes effect at the next update, as one from the command line does. While the data node is writing (a first load, the daily update) the queue can be read and the buttons wait; they come back by themselves.

| Address | What it answers |
|---|---|
| `GET /` | The page (`quantlab/live/data_page.py`, `assets/data_node.js`) |
| `GET /status`, `GET /health`, `GET /logs?n=50` | The node and the data, as JSON; `/status` has the live nodes too (`live_nodes`) |
| `GET /review` | The queue: every item, without prices |
| `GET /review/prices?kind=&sid=&first=&last=` | The prices around one item |
| `POST /review/verdict`, `POST /review/undo` | Record a verdict on one item; take it back |
| `GET /docs` | Every field (FastAPI's page) |

Unlike a live node's API, this one writes, so who may write matters (`quantlab/live/data_api.py`):

- **This machine only.** Docker publishes the port on `127.0.0.1`. There is no sign-in: before the page is reachable from anywhere else, it needs one.
- **From this page only.** A write is refused (403) when the request was not addressed to a local name, or was sent by another site's page (a browser says where a request comes from).
- **Under a name.** Verdicts are recorded as whoever started the data node: their git user name, kept in `node.json` (`by`). With no name set the page shows the queue and takes no verdict.

### In cloud mode the data node is the cloud service

All of the above is a laptop with its own data (`QUANTLAB_MODE=local`, the default). On a laptop that works on a bucket (`QUANTLAB_MODE=cloud`, [Cloud deployment](9-cloud-deployment.md)) the data node is the service that runs the daily pipeline, the one writer of the master copy; no `ql-data` container is started, and `ql data node start` is refused. A live node follows the bucket:

| What happens | What the live node does |
|---|---|
| The data node has written the day | Sees the new version at its next wake-up, downloads the files it reads, trades the day |
| The data node has not written it yet, or failed that day | Says in `node.log` that it is waiting for the data node, and trades nothing new until the day is there |

Its container gets the laptop's mode and the laptop's Google credentials file, mounted read-only (`gcloud auth application-default login` leaves one; or `GOOGLE_APPLICATION_CREDENTIALS`), to download from the bucket. Without such a file `ql live start` says so and starts nothing. The file itself may allow writing: it is the node's code that never writes the bucket. A key that can only read is the safer file to give it.

## A node is a Docker container

Since 2026-12-21 every node runs in its own Docker container, the way QuantConnect's LEAN runs a live algorithm, and that is the only way a node runs (`quantlab/live/docker.py`). You need [Docker Desktop](https://docs.docker.com/get-docker/) open; `ql live start` does the rest:

```mermaid
flowchart LR
    S["ql live start rsi_dip"] --> B["docker build<br/>image quantlab-node<br/>(QuantLab's code and dependencies)"]
    B --> R["docker run<br/>container ql-rsi_dip-sim"]
    R --> M["sees: data/, strategies/ and .env (read only),<br/>data/live/rsi_dip/sim/ (read and write)"]
    R --> P["its API on 127.0.0.1:8701"]
    R -.->|"--broker ibkr"| G["IB Gateway on the laptop"]
```

| What | How |
|---|---|
| The image | `quantlab-node`, built from `Dockerfile.node` at every start. Docker reuses what did not change, so it takes a second; the first build downloads the dependencies and takes minutes |
| The container | `ql-<name>-<broker>`, one per node. `docker ps` shows them; `ql live stop` removes it |
| Your files | The data directory, `strategies/` and `.env` are **mounted**, not copied, and read-only: the node trades the code and the data on your laptop. The one folder it can write is its own, `data/live/<name>/<broker>/`, where its account is. (In cloud mode the data directory is the copy it downloads into, so there it is writable) |
| The data node | `ql-data`, from the same image, with the data directory writable: the only container that is |
| QuantLab's own code | Copied into the image when it is built: after updating QuantLab, stop and start the node |

### The nodes come back after a restart

Docker starts a node's container again by itself (`--restart unless-stopped`), and the data node's the same way, so nothing else is needed (until 2026-12-21 this was `ql autostart`, a launchd agent, which is gone):

| What happens | What follows |
|---|---|
| The laptop restarts, or Docker Desktop is quit and opened again | The node stops after the tick in progress, and comes back with Docker. The account carries on in a new segment (`restarted`) |
| The node's process dies | Docker starts the container again at once |
| `ql live stop` | The container is removed: it does not come back |
| The strategy failed | The node stops trading and shows `failed`; its container waits, doing nothing, until `ql live stop` or `ql live start`. Docker does not run the failing strategy again and again |

It needs two things from the machine. **Docker Desktop open**: set it to start when you log in (its Settings > General), or the nodes wait until you open it; meanwhile `ql live list` shows them `stopped` or `crashed`. And a laptop that is **awake**: a sleeping laptop runs nothing, and the nodes catch up, day by day, when it wakes.

Checked on macOS with Docker Desktop (2026-12-21): a node in a container reads the data as fast as the laptop does (the same replay of a strategy took 82.8 s against 81.9 s), comes back after Docker restarts, and reaches IB Gateway. Not tried on Linux or Windows.

## One account per strategy

```mermaid
flowchart LR
    C["ql live start &lt;name&gt;"] --> N1["first tick:<br/>account a1 opens<br/>with set_cash"]
    N1 --> N2["each new trading day:<br/>one more day stored"]
    N2 -->|"code changes,<br/>or the node restarts"| S["a new segment:<br/>same account,<br/>same cash and positions"]
    S --> N2
```

There is exactly one running account per strategy. Starting cash comes from `set_cash` in the code (the engine's default is $100,000).

| You do | What happens |
|---|---|
| `ql live start <name>` the first time | Account `a1` opens and stores its first orders |
| Change the strategy's code or its `parameters` | The account goes on; the node starts the new code at its next tick, as a new **segment** |
| `ql live stop <name>`, later `ql live start <name>` | The same account carries on in a new segment, trading the days it missed one by one |

## A tick: one day forward for each new day

```mermaid
sequenceDiagram
    participant N as Node tick
    participant S as Strategy in memory<br/>(a LiveSession)
    participant L as data/live/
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
| `new account` | The first `ql live start` |
| `code changed` | A tick finds another **code fingerprint** (the folder's code and data files and its `parameters`, not comments: [Strategies are folders](6-strategies.md#the-code-fingerprint)) than the one it runs. The node starts the new code itself; no restart needed |
| `restarted` | The node was stopped, crashed or the laptop restarted, and `ql live start` (or Docker) started it again |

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
> What the strategy kept **in memory** is gone after a restart or a code change: the account is kept, the strategy starts fresh. It rebuilds what it can from `set_warm_up` and from its object store (`data/live/<name>/<broker>/<account>/objects/`, which lives on). This is the one place an account can differ from a backtest of the same days.

A segment recorded before 2026-12-03 has its fingerprint in the old format, which can't be compared: a start on one counts as `restarted`, not as a code change nobody made.

> [!WARNING]
> The new segment keeps every position it inherits. Code that only ever changes the stocks it picks (for example with `EqualWeightingPortfolioConstructionModel`, which emits targets only for its own insights) never sells a holding it doesn't know about. To clear them, liquidate on the first day: `self.liquidate()` in a scheduled event.

## When something fails

| What | The node |
|---|---|
| The strategy raises, can't be loaded, its folder is gone, or it calls `quit()` | Stops, and shows `failed` with the reason in `ql live list`, `ql live logs` and `ql doctor`, as QuantConnect stops an algorithm on a runtime error. No stored day changes. Fix the strategy, then `ql live start` |
| Anything else (the data copy can't be read, a full disk) | Logs it and tries again at the next tick, from the stored account |
| QuantLab itself was updated | Keeps running the engine it started with; its log says so. Stop and start the node to use the new one |

## Where it is kept

```mermaid
flowchart TB
    A["data/live/&lt;strategy&gt;/sim/index.json<br/>accounts and their segments"] --> I["data/live/&lt;strategy&gt;/sim/a1/index.json<br/>one row per day, totals, statistics"]
    I --> D1["data/live/&lt;strategy&gt;/sim/a1/2026-12-30.json"]
    I --> D2["data/live/&lt;strategy&gt;/sim/a1/2026-12-31.json<br/>written once"]
```

All on your laptop, in the data directory; never uploaded (`quantlab/live/paper.py`):

| File | Holds | Changes |
|---|---|---|
| `live/<strategy>/<broker>/index.json` | Every account: id, start, end, status, starting cash, its segments (start, end, the day it took over from, why it started, code fingerprint, parameters, commit) | Each tick that stores a day or starts a segment |
| `live/<strategy>/<broker>/<account>/index.json` | One row per day (cash, equity, SPY, fills, fees, dividends, value traded, log lines), totals, and the statistics and charts so far (computed with the same code as a backtest's) | Each tick that stores a day |
| `live/<strategy>/<broker>/<account>/<day>.json` | One trading day: cash, holdings, equity, positions (with weight and the day each was first held), the fills at that open, the orders placed for the next open, every order waiting for it (what a restart resumes from), that day's log, and the code, engine and data versions | Never: written once |
| `live/<strategy>/<broker>/<account>/objects/` | The strategy's object store | When the strategy saves to it |
| `live/<strategy>/<broker>/<account>/runs/s<n>/` | Segment n's run directory, as a backtest's: `log.txt`, `insights/`, and `run.json` once it ends | While the segment runs |

An account's first file is the day before its first trading day: the starting cash and the first orders. Day files written before 2026-12-20 (format 1, from the replays) also carry `drift` and `backfilled`; such an account carries on as it is.

## Ask a node: its API

While it runs, every node answers questions about itself over HTTP (since 2026-12-21; `quantlab/live/api.py`), so a script, a dashboard or `curl` can see what it is doing without reading its files:

```bash
uv run ql live list                      # the API column is each node's port, e.g. :8701
curl http://127.0.0.1:8701/status        # what the node is doing
curl http://127.0.0.1:8701/account       # cash, equity, positions
```

| Address | Answers |
|---|---|
| `GET /health` | Is it alive: `running`, `stopped`, `failed` or `crashed`, and its last heartbeat |
| `GET /status` | The node (interval, last tick and its result, the error if it failed) and what it trades: the account, its last day, the next open, the running segment, the code and data versions |
| `GET /account` | The account after its last day: cash, equity, positions, totals and statistics. On IBKR also what IBKR reported that evening, and the positions left alone |
| `GET /orders` | The orders waiting for the next open (`?day=` for an earlier day). On IBKR also the record of the send: each order's IBKR id and status |
| `GET /fills` | The fills, newest first (`?limit=50&offset=0&symbol=SPY`) |
| `GET /days` | One row per trading day: cash, equity, the benchmark, fills, fees |
| `GET /logs` | The last lines of the node's log (`?n=50`) |
| `GET /docs` | Every address and every field, as a page you can try them on |

- **Read-only.** It answers from the files the node writes and changes nothing; there is nothing to send an order or stop a node with (`ql live stop` does that).
- **This machine only.** It listens on `127.0.0.1` and has no password: nothing outside the laptop reaches it.
- **One port per node.** The first free one from 8701, kept in `node.json` and used again at the next start. If another program has it, the node takes the next; if none can be had it trades on without an API and says so in its log.
- **Only while the node runs.** A stopped node answers nothing; its files are still there.

## Look at a node: its page

Open the node's address in a browser (`http://127.0.0.1:8701/`; `ql live list` shows each node's port) and the node shows itself (since 2026-12-22; `quantlab/live/page.py` draws it, `quantlab/live/view.py` reads the files):

- the node's state, and when it is not simply running, why and what to do (waiting for the data node, the strategy failed, stopped, the last tick did not finish);
- equity, return, SPY over the same days, cash, positions and fees; equity against SPY as a curve;
- the positions, the orders waiting for the next open (on IBKR: when each was sent and what IBKR said), the fills, the days and the log;
- what happens next, the node's facts (container, port, data version, code) and its segments.

A node shows only itself. Which nodes there are is `uv run ql live list` (or `docker ps`); a page of all of them belongs to a manager of nodes, which does not exist yet.

The page is read-only like the API, reloads itself every minute, and fetches nothing from the internet (the stylesheet and fonts are in `quantlab/live/assets/`). An IBKR account number is shown masked.

## The report

A live account and a backtest are the same engine and the same statistics, so an account's `report.html` is the same page as a backtest's (`quantlab/engine/report.py`): the headline numbers, equity against SPY, drawdown, the statistics table, the positions now and the last fills. On top comes the list of segments. A node rewrites it after every tick, in `data/live/<name>/<broker>/report.html`; it opens in any browser with nothing running.

## Try it before you start a node

```bash
uv run ql admin live try my_idea --from 2026-10-01
```

It runs the strategy from that day up to the next open, on simulated money, and stores nothing: you see the equity, the number of fills and the orders it would place next.

## Where it lives in the code

| File | What |
|---|---|
| `quantlab/live/node.py` | The node: the loop that holds the trader, its ticks, the state file, the log |
| `quantlab/live/api.py`, `tests/engine/test_node_api.py` | The node's read-only HTTP API |
| `quantlab/live/page.py`, `quantlab/live/view.py`, `quantlab/live/assets/` | The page a node serves beside its API, what it reads, and its stylesheet and fonts |
| `quantlab/live/paper.py` | `Trader`: the strategy's session, accounts, segments, the files (the commands: `quantlab/cli/live.py`) |
| `quantlab/engine/api.py`, `quantlab/engine/paper.py` | The engine side: `LiveSession` (a strategy moved a day at a time), `PaperBroker` (starts from an inherited account, keeps each day's positions) and the account's state |
| `quantlab/engine/report.py` | The account's `report.html` (`write_paper`) |
| `tests/engine/test_paper.py`, `tests/engine/test_paper_nodes.py` | Days, catching up, the account against its backtest, a restart, a code change, a failing strategy; nodes, and a node updating the data |
| `quantlab/live/docker.py`, `Dockerfile.node`, `tests/engine/test_node_docker.py` | The container: every `docker` command QuantLab runs, and the image |
