# The IBKR broker

`ql live start <name> --broker ibkr` runs a strategy on an **IBKR paper account** (an account number starting with `DU`), from your laptop, through IB Gateway. It is the [live node](11-live-trading.md) with three differences: the account is the broker's, each day's open is the broker's, and the node sends the orders. Real-money accounts are refused. This page shows what a day looks like, when orders are sent, and what is kept.

> [!IMPORTANT]
> An IBKR node **sends the orders itself**. Every evening it writes the orders for the next open and sends them to IBKR, as market-on-open orders; nobody is asked. (Until 2026-12-21 they waited for `ql live send`, which is gone.) To see what a strategy would do without sending anything, start it on the simulated broker: `ql live start <name>`.

## Setup

1. Open **IB Gateway** on this laptop and log in to your paper account. In Configure > API > Settings, tick "Enable ActiveX and Socket Clients" and untick "Read-Only API"; the port is 4002 (the Gateway's paper port).
2. Add the account to `.env`: `QUANTLAB_IB_ACCOUNT=DU1234567`.
3. `uv run ql live check` connects read-only and prints the account, its money and its positions.

The Gateway restarts once a day and asks for your phone every week. A node connects for each use and disconnects, so there is nothing to reconnect: if the Gateway is closed when the node needs it, the node says so in its log and tries again at its next wake-up, with the strategy still in memory.

## A day

```mermaid
sequenceDiagram
    participant N as Node (strategy in memory)
    participant G as IB Gateway
    participant F as data/live/name/ibkr/
    Note over N: evening of T: the data has T
    N->>G: the account now, T's executions
    N->>N: T from its open (IBKR's fills, IBKR's account)<br/>to its close, then D's events before the open
    N->>F: T's day file: the orders for D's open
    N->>G: market-on-open orders for D
    N->>F: sent/D.json, once
    Note over G: D's open: IBKR fills them
    Note over N: evening of D: the same, with D's executions
```

`T` is the last day of data, `D` the next trading day. The strategy is the one a backtest and a simulated account run (`LiveSession`, see [The engine](5-engine.md#a-live-session)); what differs between the two brokers:

| | `sim` | `ibkr` |
|---|---|---|
| The account | Simulated, starts with `set_cash` | The IBKR account: its cash and positions, read every day. `set_cash` is not used |
| A day's open | Simulated: waiting orders fill at the data's open price, with modeled slippage and fees | Not simulated: an order is filled by IBKR's executions of it, at their price and fee. One with no execution is canceled |
| After the open | The simulated account | The account is taken as IBKR has it, whatever the reason it differs (a dividend, interest, a split, a trade you made by hand); the log says what changed |
| Orders for the next open | Fill at the next simulated open | Sent to IBKR by the node as soon as they are written |

Because the account is the broker's, **one IBKR account trades one strategy**: a second strategy on the same account is refused. The same strategy can run on `sim` at the same time: the two accounts are side by side in `data/live/<name>/sim/` and `data/live/<name>/ibkr/`.

## Commands

| Command | What it does |
|---|---|
| `ql live check` | Connect read-only: the account, its money, its positions |
| `ql live start <name> --broker ibkr [--every 10m]` | Check the Gateway and the account, then start the node. The first evening it takes the account as it is, runs the last day, writes the first orders and sends them |
| `ql live list` | Every node, its broker and account, and whether the next open's orders are sent |
| `curl http://127.0.0.1:<port>/orders` | The same from the node's [API](11-live-trading.md#ask-a-node-its-api): the orders for the next open and what IBKR said to each |
| `ql live logs <name>`, `ql live stop <name>` | As for any node; add `--broker ibkr` when the strategy also has a `sim` node |

## Sending orders

Orders go as **market-on-open** orders (time in force OPG), by IBKR contract id, each carrying the reference `ql:<name>:<D>`: IBKR shows which strategy and open sent it, and the node finds its executions again by it.

- **Once per open.** The record is `data/live/<name>/ibkr/sent/<D>.json`, written once; an open that has one is not sent again.
- **Before the open.** After 09:30 ET on `D` nothing is sent for `D`. Exchanges stop taking market-on-open orders a couple of minutes earlier; an order IBKR does not take comes back with its error in the record and in the node's log. An order it takes shows `PreSubmitted` until the open, and IBKR's remark on it ("your order will not be placed at the exchange until 09:30") is kept as a note.
- **Tried again until the open.** If the Gateway is closed when the orders are written, the node tries at every wake-up until the open.
- **Whole shares.** An order of less than one share is left out, and so is a stock IBKR doesn't know; both are listed in the record under `skipped`.
- **Not sent means not traded.** If an open's orders could not be sent (the laptop slept through the open, the Gateway stayed closed), the next evening the node finds no executions and cancels them. The strategy sees its positions unchanged and orders again by its own logic.

## What the strategy does not see

Positions that are not US stocks (futures, options, other currencies), and stocks that QuantLab's data doesn't have, are left alone: never sold, never counted in the strategy's equity. Each day file lists them under `warnings`.

## Unattended

The data node updates the data after each close ([The data node writes the data](11-live-trading.md#the-data-node-writes-the-data-live-nodes-only-read-it)), so a node needs nobody from one day to the next: the close, the data, the day's fills from IBKR, the next open's orders, sent that evening.

Docker brings a node back after the laptop restarts ([The nodes come back after a restart](11-live-trading.md#the-nodes-come-back-after-a-restart)), and it sends orders again once it is back. IB Gateway is not QuantLab's to start: set it to start and log in by itself, and until it is there the node waits and tries again.

The node is in a container and the Gateway on the laptop: the node reaches it as `host.docker.internal` (port 4002), which Docker Desktop makes the laptop itself. Checked on macOS (2026-12-21): a container connected to the Gateway on the same laptop with nothing changed in the Gateway's settings. On Linux, where Docker has no Desktop, the Gateway may have to trust the Docker network's address; that is not tried.

## A restart, a code change, a failure

As any node ([A new segment](11-live-trading.md#a-new-segment-the-strategy-starts-again)): the strategy starts fresh in a new segment, with what it kept in memory gone, on the account's waiting orders from the last day file and, at the next day, the account as IBKR has it. A strategy that raises stops the node (`failed`). Orders already at IBKR stay there when a node stops: cancel them in IBKR if you don't want them.

## Where it is kept

All on your laptop, in `data/live/<name>/ibkr/`; never uploaded. The files are any live account's (`index.json`, `<account>/<day>.json`, `node.json`, `node.log`, `report.html`: [Where it is kept](11-live-trading.md#where-it-is-kept)), with two additions:

| File | Holds | Changes |
|---|---|---|
| `<account>/<day>.json` | Also `broker` (the IBKR account, its net liquidation and cash that evening) and `warnings` | Never: written once |
| `sent/<D>.json` | The orders sent for D's open: when, each order's IBKR id, status, error (not taken) or note (IBKR's remark on an order it took), and what was left out | Never: written once |

## Where it lives in the code

| File | What |
|---|---|
| `quantlab/live/trade.py` | `Trader` (the simulated trader on a broker's account), `waiting`, `send`, the guards |
| `quantlab/live/ibkr.py` | Every line that talks to IB Gateway (through `ib_async`), and the paper-account guard |
| `quantlab/engine/paper.py` | `PaperBroker.real_open`: an open that happened at a real broker |
| `quantlab/live/node.py` | The node, shared by both brokers (`broker="ibkr"`) |
| `quantlab/cli/live.py` | The commands |
| `quantlab/testing/live.py`, `tests/engine/test_live.py` | `FakeBroker`; no test connects to a Gateway |
