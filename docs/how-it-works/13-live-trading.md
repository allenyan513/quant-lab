# Live trading on an IBKR paper account

`ql live` takes a strategy that is [paper trading](11-paper-trading.md) and places the same positions on an Interactive Brokers **paper account** (an account id starting with `DU`), through IB Gateway on your laptop. You run it by hand, once a day, before the market opens. It shows the orders first and sends nothing unless you add `--send` and answer `y`.

The line between the two commands: `ql paper` never talks to a broker; `ql live` goes through one. Both run on your laptop only. The code: `quantlab/live/trade.py` (the orders), `quantlab/live/ibkr.py` (IB Gateway).

> [!IMPORTANT]
> `ql live` trades IBKR **paper accounts only**. An account that doesn't start with `DU` is refused before anything connects, and the Gateway's paper port (4002) is the only one it uses.

## One morning

```mermaid
flowchart LR
    D["ql data update<br/>(the night before)"] --> P["paper node trades day T<br/>data/paper/&lt;name&gt;/"]
    P --> R["ql live run &lt;name&gt;<br/>before 09:30 ET"]
    G["IB Gateway on this laptop<br/>DU account: net liq, positions"] --> R
    R -->|"--send, then y"| O["market-on-open orders<br/>for day D's open"]
    O --> F["data/live/&lt;name&gt;/&lt;D&gt;.json"]
```

T is the last day of local data, D the next trading day: the open the orders are for.

| Command | What it does |
|---|---|
| `ql live check` | Connect to IB Gateway read-only: the account, its net liquidation, cash and positions |
| `ql live run <name>` | The orders D's open needs on the IBKR account; nothing is sent, nothing is written |
| `ql live run <name> --send` | The same, then asks `Send N orders to DU… for the D open? [y/N]`; on `y` sends them as market-on-open orders and writes the record |

## What it buys and sells

The strategy's paper account says what to hold; `ql live` copies its **weights**, scaled to the IBKR account's money:

1. Paper's day T: its positions plus the orders waiting for D's open give the shares paper will hold after the open. Each is priced at T's close and divided by paper's equity: a weight.
2. Target shares on IBKR = weight × the account's net liquidation × 99% ÷ T's close, cut to whole shares. The 1% kept back is so an open above the close can't push cash below zero.
3. Order = target − shares held at IBKR. A stock that stays held is left alone when the order is under 0.5% of net liquidation, so small price moves don't make small orders every day. A stock leaving the target is always sold.

| What the IBKR account holds | What happens |
|---|---|
| A US stock the strategy holds | brought to the target |
| A US stock the strategy doesn't hold | sold: the account belongs to the strategy |
| Options, futures, cash in other currencies | left alone, with a warning |
| A stock QuantLab's data doesn't know | left alone, with a warning |

Orders go by IBKR's contract id (`conId`), looked up from the FMP symbol (`BRK-B` on FMP is `BRK B` on IBKR). A symbol IBKR doesn't know is not ordered, with a warning. Orders are market-on-open (time in force `OPG`): they fill in the opening auction at 09:30, as paper fills at the open. Overnight and weekend sessions are not used: QuantLab's daily prices cover the regular session only.

## The guards

| Guard | Why |
|---|---|
| The account starts with `DU` and is logged in to the Gateway | real money can't be traded by mistake |
| Without `--send` the connection is read-only | ib_async sends no order request at all |
| Paper's latest day must be T and its next open D | yesterday's targets are never traded today |
| Sending only before 09:30 ET on D | a market-on-open order after the open would not fill as planned |
| One send per strategy and day: the record is written once | a rerun can't double the orders |
| One IBKR account trades one strategy | two strategies would sell each other's stocks |

## Setting it up

1. Open an IBKR paper account (in Client Portal: Settings → Paper Trading Account) and install IB Gateway.
2. Log in to IB Gateway with the paper account. In Configure → Settings → API → Settings, tick **Enable ActiveX and Socket Clients**; the socket port is **4002**. Leave **Read-Only API** ticked until you want to send orders.
3. Add the account to `.env`: `QUANTLAB_IB_ACCOUNT=DU1234567`.
4. `uv run ql live check` shows the account and its money.
5. Start paper trading the strategy if it isn't already: `uv run ql paper start <name>`.

IB Gateway restarts itself once a day and asks for a 2FA on your phone once a week: open it before you run `ql live`.

## Where it is kept

Each send writes one file, never changed: `data/live/<name>/<D>.json`. It holds the account, what paper said (account, day, equity), the IBKR account before the orders (net liquidation, cash, positions), each order with the id and status IBKR gave it, what was left alone, and the warnings. Like `data/paper/`, it stays on your laptop and is never uploaded. Fills are in IBKR (Client Portal, or the Gateway's trade log).

## Not yet

- A background node that runs it every morning (as `ql paper` does), first asking, later on its own.
- Reading the fills back, and a report comparing the IBKR account with the paper account.
- Real-money accounts: a decision of its own.
