"""Trading costs: what each trade costs, as a fraction of the portfolio.

A cost model works in two steps, because what it needs is known at two
different moments:

  prepare(ctx, sids)        at the decision: what is known about each company
                            (market cap; for Impact also its daily dollar
                            volume and volatility)
  charge(delta, info, value) at the fill: the trade's cost per company, given
                            the weight change and the portfolio's dollar value

SizeTier  P5's table (half the bid-ask spread plus commission and impact, one
          way) by market cap at the decision: every dollar traded pays it,
          whatever the portfolio's size. Reproduces P5-P12.
Impact    a fixed part by size (spread + commission) plus market impact that
          grows with the trade's share of the stock's daily dollar volume,
          the square-root law:  k * daily vol * sqrt(trade $ / ADV $).
          Its cost depends on how much money is run, so it can answer
          "how much can this strategy hold" (capacity.py).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

# (minimum market cap, cost per dollar traded, one way) - P5 / P8 SIZE_COST.
SIZE_TIERS = [(10e9, 0.0005), (2e9, 0.0015), (300e6, 0.0040), (0, 0.0150)]
# The same tiers without impact: half the quoted spread plus commission.
SPREAD_TIERS = [(10e9, 0.0002), (2e9, 0.0006), (300e6, 0.0015), (0, 0.0050)]
BORROW_FEE = 0.02      # a year, on short positions (P5)


def by_tier(mcap: pd.Series, tiers: list[tuple[float, float]]) -> pd.Series:
    """Each company's rate from its market cap; no market cap = the smallest tier."""
    tiers = sorted(tiers, reverse=True)
    m = mcap.fillna(0).to_numpy(dtype=float)
    out = np.full(len(m), tiers[-1][1])
    for floor, c in reversed(tiers):
        out[m >= floor] = c
    return pd.Series(out, index=mcap.index)


class Costs:
    def prepare(self, ctx, sids: pd.Index) -> pd.DataFrame:
        return pd.DataFrame({"mcap": ctx.mcap(sids)})

    def rate(self, mcap: pd.Series) -> pd.Series:
        raise NotImplementedError

    def charge(self, delta: pd.Series, info: pd.DataFrame, value: float) -> pd.DataFrame:
        """Cost of each company's trade as a fraction of the portfolio
        (column 'cost'; a model may add more columns, kept in the trades table)."""
        mcap = info["mcap"].reindex(delta.index) if "mcap" in info else pd.Series(np.nan, index=delta.index)
        return pd.DataFrame({"cost": delta.abs() * self.rate(mcap)})

    def describe(self) -> dict:
        return {"model": type(self).__name__}


class SizeTier(Costs):
    def __init__(self, tiers: list[tuple[float, float]] = SIZE_TIERS) -> None:
        self.tiers = sorted(tiers, reverse=True)

    def rate(self, mcap: pd.Series) -> pd.Series:
        return by_tier(mcap, self.tiers)

    def describe(self) -> dict:
        return {"model": "SizeTier", "tiers": self.tiers}


class NoCosts(Costs):
    """For benchmarks that stand for an index fund."""

    def rate(self, mcap: pd.Series) -> pd.Series:
        return pd.Series(0.0, index=mcap.index)


class Impact(Costs):
    """Spread + commission by size, plus square-root market impact.

    cost per dollar traded = spread tier + k * sigma * sqrt(dollars / ADV)

    aum         starting portfolio, dollars (it then grows with the NAV)
    k           impact coefficient; ~1 in the square-root-law literature
                (Torre 1997, Almgren et al. 2005), on the daily volatility
    adv_days    sessions of dollar volume (adj close x volume) whose MEDIAN is
                the ADV - a median, so one bad print does not make a stock liquid
    vol_days    sessions of daily returns for sigma
    max_rate    no trade costs more than this per dollar
    fallback    the all-in rate by size for a stock with no volume in the
                window (often one whose trading stopped before a takeover
                closed): P5's SIZE_TIERS; its participation is left blank

    Everything is measured at the decision (known <= as_of), and the trade's
    share of ADV is kept in the trades table as `participation`.
    """

    def __init__(self, aum: float = 1e6, k: float = 1.0, spread: list[tuple[float, float]] = SPREAD_TIERS,
                 adv_days: int = 21, vol_days: int = 63, max_rate: float = 0.10,
                 fallback: list[tuple[float, float]] = SIZE_TIERS) -> None:
        self.aum, self.k, self.spread = float(aum), float(k), sorted(spread, reverse=True)
        self.adv_days, self.vol_days, self.max_rate = adv_days, vol_days, max_rate
        self.fallback = sorted(fallback, reverse=True)

    def prepare(self, ctx, sids: pd.Index) -> pd.DataFrame:
        sids = pd.Index(sids)
        mcap = ctx.mcap(sids)
        adv = ctx.prices(sids, "dollar_volume", self.adv_days).median()
        adv = adv.where(adv > 0).clip(upper=mcap.reindex(adv.index))     # bad prices: no more than the company
        sigma = ctx.returns(sids, self.vol_days).std()
        sigma = sigma.fillna(sigma.median() if sigma.notna().any() else 0.02)
        return pd.DataFrame({"mcap": mcap, "adv": adv, "sigma": sigma})

    def rate(self, mcap: pd.Series) -> pd.Series:
        """The fixed part only (spread + commission)."""
        return by_tier(mcap, self.spread)

    def charge(self, delta: pd.Series, info: pd.DataFrame, value: float) -> pd.DataFrame:
        i = info.reindex(delta.index)
        dollars = delta.abs() * value
        part = dollars / i["adv"].where(i["adv"] > 0)
        impact = self.k * i["sigma"].fillna(0.02) * np.sqrt(part)
        per_dollar = (self.rate(i["mcap"]) + impact).clip(upper=self.max_rate)
        per_dollar = per_dollar.fillna(by_tier(i["mcap"], self.fallback)).where(dollars > 0, 0.0)
        return pd.DataFrame({"cost": delta.abs() * per_dollar, "dollars": dollars,
                             "participation": part.where(dollars > 0, 0.0)})

    def describe(self) -> dict:
        return {"model": "Impact", "aum": self.aum, "k": self.k, "spread": self.spread,
                "adv_days": self.adv_days, "vol_days": self.vol_days, "max_rate": self.max_rate,
                "fallback": self.fallback}
