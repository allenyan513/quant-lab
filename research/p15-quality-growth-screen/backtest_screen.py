"""
backtest_screen.py  (P15 - does a retail "excellent companies" screen beat holding the market?)
==============================================================================================
A Chinese YouTube explainer on quantitative stock picking ends with a Finviz
screen of eleven pass/fail filters - S&P 500, USA, $10B+; gross and operating
margin > 10%; EPS growth 3Y and 5Y > 10% a year, sales growth 5Y > 10%; debt /
equity < 1; up over the year and above the 200-day average - and lists what
passes (NVDA, MSFT, GOOGL, META, ANET, FTNT, V, VEEV, DXCM, ROST). It never
tests the list. This stage does: strategies/quality_growth_screen.py, run
through qf (point-in-time data, delisted companies kept, P5's costs).

    cd research/p15-quality-growth-screen && ../../.venv/bin/python backtest_screen.py

    STEP 1  The funnel: how many $10B+ companies each filter leaves, by year
    STEP 2  The backtest: hold what passes, equal weight, monthly, vs the
            $10B+ universe held equal- and size-weighted (P10's benchmark trap)
    STEP 3  What it holds: list length, empty months, sectors, the names
            that stay longest, turnover
    STEP 4  Checks fixed in advance: since 2023, before costs, the same
            screen on every eligible company (not only $10B+), and next to
            SUE (P10.5's winner) over the same months

Fixed BEFORE running (rules: research.md): the eleven filters and their
thresholds are the video's; the only reading choices are the strategy's
docstring (TTM margins, annual EPS / sales CAGR with a four-quarter stand-in,
negative equity fails, 252-session year). No threshold is tuned here. The
whole window qf has is used: decisions 2019-01 .. 2026-08 (the month-end panel
starts 2019-01), returns 2019-02 .. 2026-09. Expected sign: none from
literature for this exact screen; quality + growth + momentum each have
papers behind them (Novy-Marx 2013, Jegadeesh-Titman 1993), so a small
positive edge over equal weighting is the hopeful reading, and the honest
question is whether it beats simply holding the giants.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT))
from qf import Context, Data  # noqa: E402
from qf.analytics import performance as P  # noqa: E402
from qf.analytics.stats import nw_t  # noqa: E402
from qf.backtest import run_backtest  # noqa: E402
from qf.sim.costs import NoCosts  # noqa: E402
from strategies.quality_growth_screen import CONDITIONS, QualityGrowthScreen  # noqa: E402
from strategies.sue_large_caps import SueLargeCaps  # noqa: E402

START, END = "2019-01-01", "2026-08-31"


def pct(x, d=1):
    return "" if pd.isna(x) else f"{x * 100:+.{d}f}%"


def active_line(name: str, r: pd.Series, b: pd.Series) -> str:
    a = (r - b.reindex(r.index)).dropna()
    return (f"  {name:<34} strategy {pct(P.annual(r.loc[a.index])):>7}/yr  benchmark {pct(P.annual(b.loc[a.index])):>7}/yr"
            f"  active {pct(a.mean(), 2):>7}/month  NW t {nw_t(a):+.1f}  ahead {np.mean(a > 0):.0%}  ({len(a)} months)")


def main() -> None:
    data = Data(engine=True)
    strat = QualityGrowthScreen()
    sec = data.table("securities").set_index("sid")

    print("STEP 1 - The funnel: companies left after each filter (average over the year's month ends)")
    print("=" * 100)
    months = data.calendar.month_ends(START, END)
    rows, held = [], {}
    for day in months:
        ctx = Context(data, day)
        u = strat.universe(ctx)
        c = strat.conditions(ctx, u)
        keep = pd.Series(True, index=u)
        row = {"month": day, "$10B+": len(u)}
        for col in CONDITIONS:
            keep &= c[col]
            row[col] = int(keep.sum())
        row.update({f"alone: {col}": int(c[col].sum()) for col in CONDITIONS})
        rows.append(row)
        held[day] = list(keep.index[keep.to_numpy()])
    f = pd.DataFrame(rows).set_index("month")
    cum = ["$10B+", *CONDITIONS]
    print("Cumulative (each column = all filters up to it):")
    print(f[cum].groupby(f.index.year).mean().round(0).astype(int).to_string())
    print("\nEach filter alone, share of the $10B+ companies passing it:")
    alone = f[[f"alone: {c}" for c in CONDITIONS]].div(f["$10B+"], axis=0)
    alone.columns = CONDITIONS
    print(alone.groupby(alone.index.year).mean().map(lambda x: f"{x:.0%}").to_string())
    print(f"\nPassing all: median {f[CONDITIONS[-1]].median():.0f}, min {f[CONDITIONS[-1]].min()}, "
          f"max {f[CONDITIONS[-1]].max()}; months with none: {(f[CONDITIONS[-1]] == 0).sum()} of {len(f)}")

    print("\n\nSTEP 2 - The backtest (qf run_backtest: next-close fills, P5's costs, registered)")
    print("=" * 100)
    run = run_backtest(strat, START, END, data=data, label="P15 main test")
    print(f"run {run.id}  (runs/{run.id}/report.md, report.html)\n")
    print(run.report())

    print("\n\nSTEP 3 - What it holds")
    print("=" * 100)
    n = pd.Series({d: len(v) for d, v in held.items()})
    print("Names held at each year's month ends (median / min / max):")
    print(n.groupby(n.index.year).agg(["median", "min", "max"]).to_string())
    stays = pd.Series([s for v in held.values() for s in v]).value_counts()
    top = stays.head(15)
    print(f"\nThe 15 names held most often ({len(months)} month ends; {stays.size} different names in all):")
    print("  " + ", ".join(f"{sec.loc[s, 'ticker']} {k}" for s, k in top.items()))
    sect = pd.concat([sec.loc[v, "sector"].value_counts(normalize=True).rename(d) for d, v in held.items() if v],
                     axis=1).T.fillna(0)
    print("\nSector shares of the list (average of the month ends, equal weight):")
    print(sect.mean().sort_values(ascending=False).map(lambda x: f"{x:.0%}").to_string())
    universe_sect = pd.concat([sec.loc[strat.universe(Context(data, d)), "sector"].value_counts(normalize=True)
                               .rename(d) for d in months], axis=1).T.fillna(0).mean()
    print("\n... and the $10B+ universe's, for comparison:")
    print(universe_sect.sort_values(ascending=False).map(lambda x: f"{x:.0%}").to_string())
    changes = [len(set(b) - set(a)) / max(len(b), 1) for a, b in zip(held.values(), list(held.values())[1:])]
    print(f"\nNew names each month as a share of the list: median {np.median(changes):.0%}, mean {np.mean(changes):.0%}")

    print("\n\nSTEP 4 - Checks fixed in advance")
    print("=" * 100)
    m = run.monthly
    r = m["strategy"]
    since = r.index >= pd.Period("2023-01", "M")
    for b in [c for c in m.columns if c != "strategy"]:
        print(active_line(f"all months vs {b}", r, m[b]))
        print(active_line(f"since 2023 vs {b}", r[since], m[b]))
    gross = run_backtest(strat, START, END, data=data, costs=NoCosts(), register=False, save=False, analysis=False)
    print(active_line("before costs vs universe_equal", gross.monthly["strategy"], m["universe_equal"]))
    print(active_line("before costs vs universe_size", gross.monthly["strategy"], m["universe_size"]))
    every = run_backtest(QualityGrowthScreen(min_mcap=0.0), START, END, data=data, save=False, analysis=False,
                         label="P15 check: every eligible company")
    em = every.monthly
    print("\nThe same screen on every eligible company, against that whole universe:")
    for b in [c for c in em.columns if c != "strategy"]:
        print(active_line(f"all sizes vs {b}", em["strategy"], em[b]))
    print(f"  names held (median): {every.result.daily['holdings'].median():.0f}")
    sue = run_backtest(SueLargeCaps(), START, END, data=data, register=False, save=False, analysis=False)
    print("\nSUE large caps (P10.5) over the same months, for reference (not a new trial):")
    print(active_line("SUE vs universe_equal", sue.monthly["strategy"], m["universe_equal"]))
    print(active_line("SUE vs universe_size", sue.monthly["strategy"], m["universe_size"]))
    both = pd.concat([r, sue.monthly["strategy"]], axis=1).dropna()
    print(f"  correlation of the two strategies' monthly returns: {both.corr().iloc[0, 1]:.2f}")


if __name__ == "__main__":
    main()
