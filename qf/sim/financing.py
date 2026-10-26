"""Financing: what holding a position costs besides trading it.

Long-only, holding costs nothing (cash earns nothing in excess of the risk-
free rate, which is how every return in qf is measured). Once a strategy
shorts or levers, three things matter, and the engine charges them every
session through Financing:

  borrow fee   a short position pays a yearly fee on its value to the stock
               lender, by company size at the decision (general collateral
               for large caps, more for small, hard-to-borrow ones)
  leverage     negative cash (longs bought on margin) pays `spread` over the
               risk-free rate a year
  margin       Reg T: positions may not exceed 1 / initial times the equity
               (2x gross: 100/100 long-short, or 200% long). A target above
               that is scaled down before it is traded. If drift pushes
               the maintenance requirement (25% of longs, 30% of shorts)
               above the equity, the broker calls: the book is cut back to
               the initial limit at the next session, and the day is
               marked `margin_call`.

rf=True adds the risk-free rate (French's RF) to positive cash and to the
margin loan, for TOTAL rather than excess returns; it is off by default so
long-only runs stay exactly as P5-P12 measured them.

Fees and rates are per year and accrued per session (/ 252).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from qf.sim.costs import by_tier

# (minimum market cap, borrow fee a year): ~GC for $10B+, rising for small caps.
BORROW_TIERS = [(10e9, 0.0030), (2e9, 0.0060), (300e6, 0.0150), (0, 0.0500)]
SESSIONS_A_YEAR = 252


class Financing:
    def __init__(self, borrow: list[tuple[float, float]] = BORROW_TIERS, spread: float = 0.005,
                 initial: float = 0.5, maintenance_long: float = 0.25, maintenance_short: float = 0.30,
                 rf: bool = False) -> None:
        self.borrow, self.spread, self.initial = sorted(borrow, reverse=True), spread, initial
        self.maintenance_long, self.maintenance_short, self.rf = maintenance_long, maintenance_short, rf

    @property
    def max_gross(self) -> float:
        return 1.0 / self.initial

    def fee_rates(self, info: pd.DataFrame, sids: pd.Index) -> pd.Series:
        """Each company's yearly borrow fee from its market cap at the decision."""
        mcap = info["mcap"].reindex(sids) if "mcap" in info else pd.Series(np.nan, index=sids)
        return by_tier(mcap, self.borrow)

    def limit(self, target: pd.Series) -> pd.Series:
        """Scale a target down to the initial margin limit (gross <= 1 / initial)."""
        gross = float(target.abs().sum())
        return target * (self.max_gross / gross) if gross > self.max_gross + 1e-12 else target

    def carry(self, weights: np.ndarray, fees: np.ndarray, cash: float, rf_day: float) -> float:
        """One session's financing as a fraction of the portfolio (negative = a cost)."""
        short = weights < 0
        fee = float((-weights[short] * fees[short]).sum()) / SESSIONS_A_YEAR
        c = 0.0 if abs(cash) < 1e-12 else cash
        loan = self.spread / SESSIONS_A_YEAR * min(c, 0.0)
        interest = c * rf_day if self.rf else 0.0
        return interest + loan - fee

    def called(self, weights: np.ndarray) -> bool:
        """The maintenance requirement exceeds the equity (weights are of equity)."""
        need = self.maintenance_long * weights[weights > 0].sum() - self.maintenance_short * weights[weights < 0].sum()
        return bool(need > 1.0 + 1e-12)

    def rf_by_session(self, data, sessions: pd.DatetimeIndex) -> pd.Series:
        """French's monthly RF spread evenly over the month's sessions (0 if not rf)."""
        out = pd.Series(0.0, index=sessions)
        if not self.rf or not data.store.exists("french"):
            return out
        f = data.table("french").set_index("month")["RF"] / 100
        month = sessions.to_period("M")
        per = pd.Series(sessions, index=sessions).groupby(month).transform("size").to_numpy()
        return pd.Series(f.reindex(month).fillna(0.0).to_numpy() / per, index=sessions)

    def describe(self) -> dict:
        return {"model": "Financing", "borrow": self.borrow, "spread": self.spread, "initial": self.initial,
                "maintenance": [self.maintenance_long, self.maintenance_short], "rf": self.rf}
