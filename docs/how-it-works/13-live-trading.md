# Live trading

Live trading runs a strategy on an **IBKR paper account** (an account number starting with `DU`), from your laptop, through IB Gateway. It is the paper-trading node with two differences: the account is the broker's, and each day's open is the broker's. Real-money accounts are refused. This page shows what a day looks like, when orders are sent, and what is kept.

> [!IMPORTANT]
> By default `ql live` **sends nothing**. Every evening it writes the orders for the next open and waits; `ql live send <name>` shows them, asks, then sends them. `ql live start <name> --send` makes the node send them itself.

## Setup

1. Open **IB Gateway** on this laptop and log in to your paper account. In Configure > API > Settings, tick "Enable ActiveX and Socket Clients"; the port is 4002 (the Gateway's paper port).
2. Add the account to `.env`: `QUANTLAB_IB_ACCOUNT=DU1234567`.
3. `uv run ql live check` connects read-only and prints the account, its money and its positions.

The Gateway restarts once a day and asks for your phone every week. `ql live` connects for each use and disconnects, so there is nothing to reconnect: if the Gateway is closed when the node needs it, the node says so in its log and tries again at its next wake-up, with the strategy still in memory.

## A day

```mermaid
sequenceDiagram
    participant N as Node (strategy in memory)
    participant G as IB Gateway
    participant F as data/live/
    participant Y as You
    Note over N: evening of T: the data has T
    N->>G: the account now, T's executions
    N->>N: T from its open (IBKR's fills, IBKR's account)<br/>to its close, then D's events before the open
    N->>F: T's day file: the orders for D's open, not sent
    Y->>N: ql live send (before 09:30 ET on D)
    N->>G: market-on-open orders for D
    N->>F: sent/D.json, once
    Note over G: D's open: IBKR fills them
    Note over N: evening of D: the same, with D's executions
```

`T` is the last day of data, `D` the next trading day. The strategy is the one a backtest and a paper account run (`LiveSession`, see [The engine](5-engine.md#a-live-session)); two things differ from [paper trading](11-paper-trading.md):

| | Paper | Live |
|---|---|---|
| The account | Simulated, starts with `set_cash` | The IBKR account: its cash and positions, read every day. `set_cash` is not used |
| A day's open | Simulated: waiting orders fill at the data's open price, with modeled slippage and fees | Not simulated: an order is filled by IBKR's executions of it, at their price and fee. One with no execution is canceled |
| After the open | The simulated account | The account is taken as IBKR has it, whatever the reason it differs (a dividend, interest, a split, a trade you made by hand); the log says what changed |
| Orders for the next open | Fill at the next simulated open | Written, then sent only by `ql live send` or by a node started with `--send` |

Because the account is the broker's, **one IBKR account trades one strategy**: a second strategy on the same account is refused.

## Commands

| Command | What it does |
|---|---|
| `ql live check` | Connect read-only: the account, its money, its positions |
| `ql live start <name> [--every 10m]` | Check the Gateway and the account, then start the node. The first evening it takes the account as it is, runs the last day, and writes the first orders. Nothing is sent |
| `ql live start <name> --send` | The same, and the node sends each open's orders itself (it asks once, when you start it) |
| `ql live send <name>` | Show the orders waiting for the next open, ask, then send them as market-on-open orders |
| `ql live list` | Every node, its account, and whether the next open's orders are sent |
| `ql live logs <name>`, `ql live stop <name>` | As `ql paper` |

## Sending orders

Orders go as **market-on-open** orders (time in force OPG), by IBKR contract id, each carrying the reference `ql:<name>:<D>`: IBKR shows which strategy and open sent it, and the node finds its executions again by it.

- **Once per open.** A second send for the same open is refused; the record is `data/live/<name>/sent/<D>.json`, written once.
- **Before the open.** After 09:30 ET on `D` a send is refused. Exchanges stop taking market-on-open orders a couple of minutes earlier; an order IBKR does not take comes back with its error in the record and on the screen. An order it takes shows `PreSubmitted` until the open, and IBKR's remark on it ("your order will not be placed at the exchange until 09:30") is a note, listed under "IBKR says".
- **Whole shares.** An order of less than one share is left out, and so is a stock IBKR doesn't know; both are listed under "Left out".
- **Not sent means not traded.** If nobody sends an open's orders, the next evening the node finds no executions and cancels them. The strategy sees its positions unchanged and orders again by its own logic.

A node started with `--send` tries at every wake-up until the open, so a Gateway that was closed in the evening is not the end of that open's orders.

## What the strategy does not see

Positions that are not US stocks (futures, options, other currencies), and stocks that QuantLab's data doesn't have, are left alone: never sold, never counted in the strategy's equity. Each day file lists them under `warnings`.

## Unattended

A live node updates the data itself after each close, as a paper node does ([The node keeps the data up to date](11-paper-trading.md#the-node-keeps-the-data-up-to-date)). Started with `--send`, it then needs nobody from one day to the next: the close, the data, the day's fills from IBKR, the next open's orders, sent that evening.

`ql autostart on` brings a node back after the laptop restarts ([The nodes come back after a restart](11-paper-trading.md#the-nodes-come-back-after-a-restart)). A node that was started with `--send` sends again once it is back: it was told to when it was started, and `ql autostart` lists which nodes do. IB Gateway is not QuantLab's to start: set it to start and log in by itself, and until it is there the node waits and tries again.

## A restart, a code change, a failure

As a paper node ([Paper trading](11-paper-trading.md#a-new-segment-the-strategy-starts-again)): the strategy starts fresh in a new segment, with what it kept in memory gone, on the account's waiting orders from the last day file and, at the next day, the account as IBKR has it. A strategy that raises stops the node (`failed`). Orders already at IBKR stay there when a node stops: cancel them in IBKR if you don't want them.

## Where it is kept

All on your laptop, in `data/live/<name>/`; never uploaded. The files are a paper account's (`index.json`, `<account>/<day>.json`, `node.json`, `node.log`, `report.html`: [Where it is kept](11-paper-trading.md#where-it-is-kept)), with two additions:

| File | Holds | Changes |
|---|---|---|
| `<account>/<day>.json` | Also `broker` (the IBKR account, its net liquidation and cash that evening) and `warnings` | Never: written once |
| `sent/<D>.json` | The orders sent for D's open: who sent them (`hand` or `node`), when, each order's IBKR id, status, error (not taken) or note (IBKR's remark on an order it took), and what was left out | Never: written once |

## Where it lives in the code

| File | What |
|---|---|
| `quantlab/live/trade.py` | `Trader` (the paper trader on a broker's account), `waiting`, `send`, the guards |
| `quantlab/live/ibkr.py` | Every line that talks to IB Gateway (through `ib_async`), and the paper-account guard |
| `quantlab/engine/paper.py` | `PaperBroker.real_open`: an open that happened at a real broker |
| `quantlab/live/node.py` | The node, shared with paper (`kind="live"`) |
| `quantlab/cli/live.py` | The commands |
| `quantlab/testing/live.py`, `tests/engine/test_live.py` | `FakeBroker`; no test connects to a Gateway |
