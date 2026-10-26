"""The paper ledger: one folder per strategy, committed to git.

    ledger/<strategy>/
      strategy.json          what was registered, and when (the first run)
      state.json             cash, positions (dollars), last marked session,
                             a decision waiting to be filled
      decisions/<date>.csv   each decision: target weight, price, shares, order
      orders/<date>.csv      the same as an order list (ticker, side, shares)
      fills.csv              every fill: session, ticker, shares, price, cost
      marks.csv              every session: NAV, cash, positions

Positions are DOLLAR values that grow by each session's total return (as
the engine's weights do), so dividends are reinvested and a re-based
adjusted price history cannot lose them. Share counts come from the price
only when an order is placed. Git's history of this folder is the proof
that each decision was written down before its returns were known.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from qf import paths

LEDGERS = paths.LEDGER       # QF_LEDGER moves it (a scratch ledger to try things on)


@dataclass
class State:
    cash: float
    positions: dict[str, float] = field(default_factory=dict)      # sid -> dollars
    tickers: dict[str, str] = field(default_factory=dict)
    last_marked: str | None = None
    pending: str | None = None                                       # decision date waiting for its fill

    @property
    def nav(self) -> float:
        return self.cash + sum(self.positions.values())


class Ledger:
    def __init__(self, strategy_name: str, root: Path = LEDGERS) -> None:
        self.dir = root / strategy_name.replace(":", "-")

    @property
    def exists(self) -> bool:
        return (self.dir / "state.json").exists()

    def register(self, description: dict, account: float) -> State:
        if self.exists:
            raise FileExistsError(f"{self.dir} is already registered")
        (self.dir / "decisions").mkdir(parents=True)
        (self.dir / "orders").mkdir()
        (self.dir / "strategy.json").write_text(json.dumps({**description, "account": account}, indent=2,
                                                           default=str))
        state = State(cash=account)
        self.save(state)
        return state

    def registration(self) -> dict:
        return json.loads((self.dir / "strategy.json").read_text())

    def load(self) -> State:
        return State(**json.loads((self.dir / "state.json").read_text()))

    def save(self, state: State) -> None:
        (self.dir / "state.json").write_text(json.dumps(state.__dict__, indent=2, sort_keys=True))

    def write_decision(self, day: pd.Timestamp, decision: pd.DataFrame) -> None:
        decision.to_csv(self.dir / "decisions" / f"{day:%Y-%m-%d}.csv", index=False)
        orders = decision[decision["order_shares"] != 0]
        out = pd.DataFrame({"ticker": orders["ticker"], "side": orders["order_shares"].map(lambda q: "BUY" if q > 0 else "SELL"),
                            "shares": orders["order_shares"].abs().astype(int), "ref_price": orders["price"].round(2)})
        out.sort_values(["side", "ticker"]).to_csv(self.dir / "orders" / f"{day:%Y-%m-%d}.csv", index=False)

    def decision(self, day: str) -> pd.DataFrame:
        return pd.read_csv(self.dir / "decisions" / f"{day}.csv", dtype={"sid": str})

    def decisions(self) -> list[str]:
        """The dates of every decision written, oldest first."""
        return sorted(f.stem for f in (self.dir / "decisions").glob("*.csv"))

    def orders(self, day: str) -> pd.DataFrame:
        f = self.dir / "orders" / f"{day}.csv"
        return pd.read_csv(f) if f.exists() else pd.DataFrame(columns=["ticker", "side", "shares", "ref_price"])

    def append(self, name: str, rows: pd.DataFrame) -> None:
        f = self.dir / name
        rows.to_csv(f, mode="a", header=not f.exists(), index=False)

    def table(self, name: str) -> pd.DataFrame:
        f = self.dir / name
        return pd.read_csv(f, dtype={"sid": str}, parse_dates=["date"]) if f.exists() else pd.DataFrame()
