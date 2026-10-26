"""Capacity: how much money a strategy can run before costs eat its edge.

    from qf.sim.capacity import capacity
    cap = capacity(SueLargeCaps(), "2023-01-01", "2026-08-31")
    cap.table()          # per starting AUM: net return, active return, costs, share of ADV traded
    cap.limits()         # the AUM where the active return halves, and where it is gone

The same strategy is run at each AUM with costs.Impact: a bigger portfolio
trades more dollars of each stock, its trades are a bigger share of the
stock's daily volume, and impact grows with the square root of that share.
The active return is against the strategy's own universe held equal (or
size) weighted at no cost, as in every report.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

from qf.analytics import performance as P
from qf.data.context import Data
from qf.sim.costs import Impact, NoCosts, SizeTier
from qf.sim.engine import Result, simulate
from qf.strategy.base import Strategy
from qf.strategy.benchmark import HoldUniverse

AUMS = (1e5, 1e6, 1e7, 1e8, 1e9, 1e10)


def participation(trades: pd.DataFrame) -> dict:
    """How big the trades were against the stocks' daily dollar volume
    (dollar-weighted: a $1M trade counts a thousand times a $1k one)."""
    if "participation" not in trades:
        return {"ADV share (median $)": np.nan, "ADV share (95% $)": np.nan, "$ over 10% ADV": np.nan}
    t = trades[(trades["dollars"] > 0) & trades["participation"].notna()]
    if t.empty:
        return {"ADV share (median $)": np.nan, "ADV share (95% $)": np.nan, "$ over 10% ADV": np.nan}
    order = t.sort_values("participation")
    cum = order["dollars"].cumsum() / order["dollars"].sum()
    at = lambda q: float(order["participation"].iloc[int(np.searchsorted(cum.to_numpy(), q))])
    return {"ADV share (median $)": at(0.5), "ADV share (95% $)": at(0.95),
            "$ over 10% ADV": float(t.loc[t["participation"] > 0.10, "dollars"].sum() / t["dollars"].sum())}


@dataclass
class Capacity:
    strategy: str
    benchmark: str
    results: dict[str, Result]
    bench: Result

    def table(self) -> pd.DataFrame:
        b = self.bench.monthly()
        rows = {}
        for label, res in self.results.items():
            m = res.monthly()
            act = (m - b.reindex(m.index)).dropna()
            years = len(m) / 12
            rows[label] = {"return / year": P.annual(m), "active / month": float(act.mean()),
                           "NW t": P.versus(m, b)["NW t"], "costs / year": float(res.daily["cost"].sum() / years),
                           **participation(res.trades)}
        return pd.DataFrame(rows).T

    def limits(self) -> dict:
        """AUM (log-interpolated between the levels run) where the active
        return falls to half of the smallest portfolio's, and to zero."""
        t = self.table()
        t = t[[i.startswith("$") for i in t.index]]
        aum = np.array([_dollars(i) for i in t.index])
        act = t["active / month"].to_numpy()

        def crossing(level: float) -> float:
            below = np.nonzero(act <= level)[0]
            if not len(below):
                return float("inf")
            j = below[0]
            if j == 0:
                return float(aum[0])
            x0, x1, y0, y1 = np.log10(aum[j - 1]), np.log10(aum[j]), act[j - 1], act[j]
            return float(10 ** (x0 + (level - y0) * (x1 - x0) / (y1 - y0)))

        return {"edge at smallest AUM / month": float(act[0]), "half the edge": crossing(act[0] / 2),
                "no edge": crossing(0.0)}

    def markdown(self) -> str:
        t = self.table()
        pct = lambda v, d=1: "" if pd.isna(v) else f"{v * 100:+.{d}f}%"
        lines = [f"## Capacity: {self.strategy}", "",
                 f"Square-root impact (costs.Impact); active = vs `{self.benchmark}` at no cost. "
                 "ADV share = trade dollars / the stock's median daily dollar volume, dollar-weighted.", "",
                 "| starting AUM | return / year | active / month | NW t | costs / year | ADV share (median $) "
                 "| ADV share (95% $) | $ over 10% ADV |", "|---|---|---|---|---|---|---|---|"]
        for i, r in t.iterrows():
            lines.append(f"| {i} | {pct(r['return / year'])} | {pct(r['active / month'], 2)} | {r['NW t']:+.1f} | "
                         f"{r['costs / year'] * 100:.2f}% | {_share(r['ADV share (median $)'])} | "
                         f"{_share(r['ADV share (95% $)'])} | {_share(r['$ over 10% ADV'])} |")
        lim = self.limits()
        lines += ["", f"Active return halves at about **{_fmt(lim['half the edge'])}** and is gone at about "
                      f"**{_fmt(lim['no edge'])}** (starting AUM, log-interpolated between the levels run).", ""]
        return "\n".join(lines)


def _fmt(aum: float) -> str:
    if not np.isfinite(aum):
        return "more than the largest level run"
    for unit, v in (("B", 1e9), ("M", 1e6), ("k", 1e3)):
        if aum >= v:
            return f"${aum / v:,.3g}{unit}"
    return f"${aum:,.0f}"


def _dollars(label: str) -> float:
    return {"k": 1e3, "M": 1e6, "B": 1e9}[label[-1]] * float(label[1:-1].replace(",", ""))


def _share(v: float) -> str:
    return "" if pd.isna(v) else f"{v:.2%}"


def capacity(strategy: Strategy, start, end, *, aums=AUMS, k: float = 1.0, fill: str | None = None,
             benchmark: str = "equal", universe: str = "qf", data: Data | None = None) -> Capacity:
    """Run `strategy` with costs.Impact at each starting AUM (and once with
    P5's SizeTier table, for reference)."""
    data = data if data is not None else Data(engine=True, universe=universe)
    results = {"SizeTier (P5)": simulate(strategy, data, start, end, costs=SizeTier(), fill=fill)}
    for a in aums:
        results[_fmt(a)] = simulate(strategy, data, start, end, costs=Impact(aum=a, k=k), fill=fill)
    bench = simulate(HoldUniverse(strategy, benchmark), data, start, end, costs=NoCosts(),
                     fill=results["SizeTier (P5)"].fill)
    return Capacity(strategy=strategy.name, benchmark=f"universe_{benchmark}", results=results, bench=bench)
