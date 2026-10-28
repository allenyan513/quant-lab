"""Factor research: does a score predict next month's return?

    from qf.research.ic import study

    def sue(ctx, sids):                                   # any function of a Context
        return ctx.latest("earnings", sids, ["sue"], max_age_days=120)["sue"]

    s = study(sue, "2021-01-01", "2026-08-31")
    s.table()          # monthly within-sector Rank IC (Newey-West t): all / large / mid / small
    s.table(universes=("all", "$10B+"))                   # or by P8-P12's dollar floors
    s.by_year()        # ... year by year, and 2023 on
    s.fifths()         # sector-neutral fifths: mean next-month return, Q5 - Q1
    s.decay()          # IC with the next 1, 3, 6, 12 months
    s.correlation(t)   # mean within-sector rank correlation with another study's score
    s.trials           # how many versions of this score have been studied (qf/runs.py)

A Strategy works too: its scores() is used (careful - scores that fill a
missing value with 0 put those companies in the middle instead of leaving
them out). Measured as P8 / P10: each universe is cut first, then the score
and the label are ranked within (month, sector) - groups of at least
`min_group` with more than one distinct value - and the two ranks are
correlated each month.
"""

from __future__ import annotations

import warnings
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime

import numpy as np
import pandas as pd

from qf.analytics.stats import newey_west_se
from qf.data.context import Context, Data
from qf.research import labels
from qf.runs import Registry, digest, source_hash
from qf.strategy.base import Strategy

Scorer = Callable[[Context, pd.Index], pd.Series]
# Size groups. The study's own: disjoint tiers by market-cap rank within each
# month, as the Russell / S&P size indexes are cut, so a tier holds the same
# number of companies as prices rise (#500 was $12.5B in 2021-01, $16.7B in
# 2026-07). P8-P12 cut by a dollar floor instead (each cut holds every bigger
# company); those stay for the reproductions and the $10B+ trading pool.
TIERS = {"large": (1, 500), "mid": (501, 1500), "small": (1501, 3000)}
CUTS = {"$300M+": 300e6, "$1B+": 1e9, "$10B+": 10e9}
SIZES = ("all", *TIERS)
CLEAN_FROM = pd.Period("2023-01", "M")      # exits complete from here (P6)


def as_scorer(score) -> Scorer:
    if isinstance(score, Strategy):
        return score.scores
    if callable(score):
        return score
    raise TypeError("score must be a Strategy or a function (ctx, sids) -> Series")


def rank_within(df: pd.DataFrame, col: str, min_group: int) -> pd.Series:
    """Percentile rank within (month, sector); NaN for a group that is too
    small or has one distinct value (P3 / P6 validate.sector_rank)."""
    g = df.groupby(["month", "sector"], observed=True)[col]
    usable = (g.transform("count") >= min_group) & (g.transform("nunique") > 1)
    return g.rank(pct=True).where(usable)


def build_panel(score, start, end, data: Data, horizons=(1,), label: str = "qf") -> pd.DataFrame:
    """One row per (month end, eligible company): sector, size, the score as
    known then, and the forward returns (the only future column)."""
    scorer = as_scorer(score)
    rows = []
    for as_of in data.calendar.month_ends(start, end):
        ctx = Context(data, as_of)
        sids = ctx.universe()
        snap = ctx.monthly(["mcap", "sector"], sids)
        s = scorer(ctx, sids)
        if isinstance(s, pd.DataFrame):
            frame = s.reindex(sids)
        else:
            frame = pd.DataFrame({"score": pd.Series(s, dtype=float).reindex(sids)})
        frame["mcap"], frame["sector"] = snap["mcap"], snap["sector"]
        frame["month"] = as_of.to_period("M")
        rows.append(frame.rename_axis("sid").reset_index())
    panel = pd.concat(rows, ignore_index=True)
    monthly = labels.monthly_returns(data, label)
    for h in horizons:
        f = labels.forward(data, h, label, monthly=monthly).stack().rename(f"fwd_{h}")
        f.index.names = ["month", "sid"]
        panel = panel.merge(f.reset_index(), on=["month", "sid"], how="left")
    return panel


@dataclass
class Study:
    name: str
    panel: pd.DataFrame
    horizons: tuple[int, ...]
    min_group: int
    label: str
    universe: str
    trials: dict | None = field(default=None, repr=False)

    def _cut(self, universe: str) -> pd.DataFrame:
        p = self.panel
        if universe == "all":
            return p
        if universe in CUTS:
            return p[p["mcap"] >= CUTS[universe]]
        if universe in TIERS:
            # Ranked among every eligible company of the month, scored or not,
            # so a factor's coverage does not move the tier's edges.
            lo, hi = TIERS[universe]
            rank = p.groupby("month")["mcap"].rank(ascending=False, method="first")
            return p[rank.between(lo, hi)]
        raise ValueError(f"size must be one of {[*SIZES, *CUTS]}, not {universe!r}")

    def ic(self, universe: str = "all", horizon: int = 1, col: str = "score") -> pd.Series:
        """The IC of each month."""
        y = f"fwd_{horizon}"
        d = self._cut(universe)
        d = d[d[col].notna() & d[y].notna()].reset_index(drop=True)
        x, r = rank_within(d, col, self.min_group), rank_within(d, y, self.min_group)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            out = pd.Series({m: x.loc[i].corr(r.loc[i], method="spearman")
                             for m, i in d.groupby("month").groups.items()}).dropna()
        out.index = pd.PeriodIndex(out.index, freq="M")
        return out.sort_index()

    def table(self, horizon: int = 1, universes=SIZES) -> pd.DataFrame:
        rows = {}
        for u in universes:
            ic = self.ic(u, horizon)
            rows[u] = {"IC": ic.mean(), "NW t": ic.mean() / newey_west_se(ic, max(3, horizon)),
                       "months": len(ic), "IC > 0": (ic > 0).mean(),
                       "stocks / month": self._cut(u).groupby("month")["score"].count().mean()}
        return pd.DataFrame(rows).T

    def by_year(self, universe: str = "all", horizon: int = 1) -> pd.Series:
        ic = self.ic(universe, horizon)
        out = ic.groupby(ic.index.year).mean()
        out.index = out.index.astype(str)
        out["years > 0"] = f"{(ic.groupby(ic.index.year).mean() > 0).sum()}/{ic.index.year.nunique()}"
        out["2023+"] = ic[ic.index >= CLEAN_FROM].mean()
        return out

    def fifths(self, universe: str = "all", horizon: int = 1) -> pd.DataFrame:
        """Sector-neutral fifths by score: equal-weighted mean forward return
        per fifth per month; Q5 - Q1 with its Newey-West t (gross, no costs)."""
        y = f"fwd_{horizon}"
        d = self._cut(universe)
        d = d[d["score"].notna() & d[y].notna()].reset_index(drop=True)
        q = np.ceil(rank_within(d, "score", self.min_group) * 5).clip(1, 5)
        by = d.assign(q=q).dropna(subset=["q"]).groupby(["month", "q"])[y]
        mean, median = by.mean().unstack(), by.median().unstack()
        spread = mean[5.0] - mean[1.0]
        out = pd.DataFrame({"mean": mean.mean(), "median": median.mean()})
        out.index = [f"Q{int(i)}" for i in out.index]
        out.loc["Q5-Q1"] = [spread.mean(), (median[5.0] - median[1.0]).mean()]
        out.attrs["NW t"] = spread.mean() / newey_west_se(spread, max(3, horizon))
        out.attrs["months"] = len(spread)
        return out

    def correlation(self, other: Study, universe: str = "all") -> float:
        """The mean of each month's within-sector rank correlation between
        this score and another study's, on the companies both score: how
        much of one the other already carries."""
        a = self._cut(universe)[["month", "sid", "sector", "score"]]
        b = other.panel[["month", "sid", "score"]].rename(columns={"score": "other"})
        d = a.merge(b, on=["month", "sid"]).dropna(subset=["score", "other"]).reset_index(drop=True)
        x, y = rank_within(d, "score", self.min_group), rank_within(d, "other", self.min_group)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            per = pd.Series({m: x.loc[i].corr(y.loc[i]) for m, i in d.groupby("month").groups.items()}, dtype=float)
        return float(per.dropna().mean())

    def decay(self, universe: str = "all") -> pd.DataFrame:
        rows = {}
        for h in self.horizons:
            ic = self.ic(universe, h)
            rows[f"{h}m"] = {"IC": ic.mean(), "NW t": ic.mean() / newey_west_se(ic, max(3, h)),
                             "months": len(ic), "IC autocorr": ic.autocorr(1)}
        return pd.DataFrame(rows).T


def study(score, start, end, *, universe: str = "qf", label: str = "qf", horizons=(1,),
          min_group: int = 10, data: Data | None = None, name: str | None = None,
          register: bool = True, registry: Registry | None = None) -> Study:
    """universe="p6" / label="p6": P6's legacy eligible flag and ret_next,
    to reproduce P8-P12; the defaults use qf's own (design doc 10b).

    register: record the study in the trial registry, family = its name,
    version = the scorer's source code and the settings."""
    data = data if data is not None else Data(engine=True, universe=universe)
    if data.universe != universe:
        raise ValueError(f"data was loaded with universe={data.universe!r}, not {universe!r}")
    horizons = tuple(sorted(set(horizons) | {1}))
    panel = build_panel(score, start, end, data, horizons, label)
    nm = name or getattr(score, "name", None) or getattr(score, "__name__", "score")
    s = Study(name=nm, panel=panel, horizons=horizons, min_group=min_group, label=label, universe=universe)
    registry = registry if registry is not None else Registry()
    version = digest({"source": source_hash(score), "start": str(start), "end": str(end), "universe": universe,
                      "label": label, "horizons": horizons, "min_group": min_group})
    if register:
        t = s.table()
        registry.record({"id": f"{datetime.now():%Y%m%d-%H%M%S}_study_{nm}_{version[:6]}", "kind": "study",
                         "family": nm, "version": version,
                         "config": {"start": str(start), "end": str(end), "universe": universe, "label": label,
                                    "horizons": list(horizons), "min_group": min_group},
                         "results": {u: {"IC": r["IC"], "NW t": r["NW t"], "months": int(r["months"])}
                                     for u, r in t.iterrows()}})
    seen = {e["version"] for e in registry.entries(nm, "study")} | {version}
    s.trials = {"family": nm, "version": version, "versions": len(seen), "runs": len(registry.entries(nm, "study")) + (not register)}
    return s
