"""Where the active return came from: sector allocation or stock selection.

Brinson-Fachler, each month, on the weights decided at the month end and the
stocks' returns over the next month (labels.monthly_returns, with delisting
returns):

    allocation_s  = (wp_s - wb_s) (Rb_s - Rb)       overweighting sectors that beat the benchmark
    selection_s   = wb_s (Rp_s - Rb_s)               picking better stocks inside a sector
    interaction_s = (wp_s - wb_s) (Rp_s - Rb_s)

They add up to the gross active return of the target weights held for the
month. The report sets that against the run's actual net active return; the
gap is costs plus the difference between holding targets month to month and
what the engine did (the fill date, drifting weights).
"""

from __future__ import annotations

import pandas as pd

from qf.data.context import Context, Data
from qf.research.labels import monthly_returns
from qf.sim.engine import Result

PARTS = ("allocation", "selection", "interaction")


def brinson(result: Result, bench: Result, data: Data, returns: pd.DataFrame | None = None) -> pd.DataFrame:
    """One row per (month the return is earned, sector): the three parts."""
    r = returns if returns is not None else monthly_returns(data)
    rows = []
    for day, wp in result.targets.items():
        earn = day.to_period("M") + 1
        if earn not in r.index or day not in bench.targets:
            continue
        wb = bench.targets[day]
        sids = wp.index.union(wb.index)
        ret = r.loc[earn].reindex(sids).fillna(0.0)
        sector = Context(data, day).sector(sids).fillna("(none)")
        p, b = wp.reindex(sids).fillna(0.0), wb.reindex(sids).fillna(0.0)
        wps, wbs = p.groupby(sector).sum(), b.groupby(sector).sum()
        rps = (p * ret).groupby(sector).sum() / wps.where(wps > 0)
        rbs = (b * ret).groupby(sector).sum() / wbs.where(wbs > 0)
        rbs = rbs.fillna(0.0)
        rps = rps.fillna(rbs)                               # no holdings in a sector: no selection there
        rb = float((wbs * rbs).sum())
        part = pd.DataFrame({"allocation": (wps - wbs) * (rbs - rb), "selection": wbs * (rps - rbs),
                             "interaction": (wps - wbs) * (rps - rbs)})
        rows.append(part.rename_axis("sector").reset_index().assign(month=earn))
    return pd.concat(rows, ignore_index=True) if rows else pd.DataFrame(columns=["sector", *PARTS, "month"])


def summary(parts: pd.DataFrame, actual_active: pd.Series, costs: pd.Series) -> pd.DataFrame:
    """Average per month: each part by sector, and the bridge from the gross
    attributed active return to the run's actual net active return."""
    months = parts["month"].nunique()
    by_sector = parts.groupby("sector")[list(PARTS)].sum() / months
    by_sector["total"] = by_sector.sum(axis=1)
    by_sector = by_sector.sort_values("total", ascending=False)
    gross = float(by_sector["total"].sum())
    common = actual_active.index.intersection(parts["month"].unique())
    act = float(actual_active.reindex(common).mean())
    cost = float(costs.reindex(common).fillna(0.0).mean())
    by_sector.attrs["bridge"] = {"attributed (gross)": gross, "costs": -cost, "timing and drift": act + cost - gross,
                                 "actual active (net)": act}
    return by_sector


def monthly_costs(result: Result) -> pd.Series:
    c = result.daily["cost"]
    out = c.groupby(c.index.to_period("M")).sum()
    return out
