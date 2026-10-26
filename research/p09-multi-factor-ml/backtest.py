"""
backtest.py  (P9.6 - the final backtest)
=========================================
Reads data/p9/xy.parquet, the IC-weighted score from walk_forward.py, P6's
panel (returns while a stock is held) and P7's French factors.

    python backtest.py

    STEP 1  Monthly or quarterly? Rebalancing vs trading costs
    STEP 2  Closer to reality: no micro-caps, long-only, size-weighted
    STEP 3  Is it just known factors? Regression on Fama-French 5 + momentum
    STEP 4  Risk, and how sure we can be

The model is chosen BEFORE this backtest: IC weighting of all 18 features,
learned walk-forward (9.1). No hyperparameters, every weight readable, the
lowest turnover of the learned models, and no model beat it (9.2-9.5).
Choosing it after trying every version here would be one more hidden test.

Unlike evaluate() in 9.1, this is a portfolio simulation:
    - each stock has a weight; between rebalances weights DRIFT with returns
    - a rebalance trades |target weight - drifted weight|, each stock at
      P5's cost for its size; a short pays a 2% yearly borrow fee
    - a stock that delists pays its delisting return (P6), then is cash
"""

from __future__ import annotations

import numpy as np
import pandas as pd

import walk_forward as wf

SCORE = "IC-weighted, all 18 (learned)"
EVERY = {"monthly": 1, "quarterly": 3}
FRENCH = wf.ROOT / "data" / "reference" / "french_monthly.parquet"
FACTORS = ["Mkt-RF", "SMB", "HML", "RMW", "CMA", "Mom"]

# What to notice, written AFTER running.
FREQ_NOTES = (
    "  -> Quarterly beats monthly: costs fall from 0.80 to 0.47% a month\n"
    "     (borrow fee included) and net rises from +0.12 to +0.74%. The\n"
    "     signals are slow (P8: ~90% of the IC left after 6 months), so\n"
    "     trading them monthly mostly buys costs.\n"
    "  -> Quarterly's GROSS is higher too (+1.21 vs +0.93%) - I cannot fully\n"
    "     explain it. Part may be that monthly re-equal-weighting keeps\n"
    "     trading against each leg's own winners.\n"
    "  -> Timing luck is real: the same quarterly strategy nets +0.38 to\n"
    "     +0.74% a month depending only on WHICH month it starts in.\n"
    "  -> Monthly turnover is 240% a year per leg - more than 9.1's count\n"
    "     of new names (~180%): restoring equal weights is trading too.\n"
    "  -> WITHOUT MICRO-CAPS there is nothing: gross already negative\n"
    "     (-0.24 to -0.28%), net -0.6% a month in every version. All of the\n"
    "     long-short profit is in companies under $300M - Phase 1's P5\n"
    "     finding, now out of sample."
)
REAL_NOTES = (
    "  -> Long-only among $300M+ companies, Q5 trails its own benchmark in\n"
    "     every version (-0.11 to -0.23% a month). Size-weighted Q5 earned\n"
    "     +1.45% a month; simply holding all of them, +1.56%.\n"
    "  -> The size-weighted quarterly version is cheap to run (46% turnover a\n"
    "     year, costs ~0) - it just has no edge to protect.\n"
    "  -> The ranking still works there (IC +0.043, under half the all-stock\n"
    "     +0.097), but in 2023-2026 it did not turn into returns: the\n"
    "     money was in avoiding small, volatile loss-makers - stocks a fund\n"
    "     holding $300M+ companies never owned in the first place."
)
FACTOR_NOTES = (
    "  -> All stocks: alpha +1.16% a month, but t 1.2 - not significant over\n"
    "     43 months. The clearest known exposure is profitability (RMW\n"
    "     +0.77, t 5.4). R2 0.56: almost half is NOT explained - French's\n"
    "     factors are built mostly from bigger stocks, and this strategy's\n"
    "     profit is micro-caps.\n"
    "  -> No micro-caps: R2 0.77 and alpha -0.11 (t -0.2). It IS known\n"
    "     factors: long profitability (RMW +0.84), long big companies (SMB\n"
    "     -0.78), short market risk (beta -0.50: calm stocks long, jumpy\n"
    "     ones short). A repackaged quality / low-risk portfolio.\n"
    "  -> Long-only: market beta 0.97, R2 0.97 - the market with a small\n"
    "     tilt to big profitable companies; alpha -0.13% (t -1.5)."
)
RISK_NOTES = (
    "  -> The best version's Sharpe, 0.43, has a 95% range of -0.62 to\n"
    "     +1.48: 44 months cannot even rule out zero. It made money in only\n"
    "     55% of months.\n"
    "  -> Its swings are large: -8.3% in May 2026, +16.4% in July 2026 (a\n"
    "     month when French's profitability factor rose 11%), a drawdown of\n"
    "     30% along the way.\n"
    "  -> Honest summary: a real, out-of-sample ranking signal (IC ~0.10,\n"
    "     t ~6), worth ~0.4-0.7% a month long-short ONLY if micro-caps can\n"
    "     be shorted at P5's costs - which is doubtful. Where a real fund\n"
    "     could trade, it is known factors and no alpha."
)


# ===========================================================================
# THE SIMULATOR
# ===========================================================================
def load() -> tuple[pd.DataFrame, pd.DataFrame]:
    d = pd.read_parquet(wf.OUT / "xy.parquet")
    d["score"] = pd.read_parquet(wf.OUT / "scores_baselines.parquet")[SCORE]
    d = d[d["month"] >= wf.TEST_FROM]
    # Returns of EVERY company-month (eligible or not): a stock bought while
    # eligible keeps its return after it stops being eligible.
    full = pd.read_parquet(wf.sf.PANEL, columns=["symbol", "month", "ret_next", "mcap"])
    return d, full


def targets(d: pd.DataFrame, fifth: int, weighting: str) -> dict[pd.Period, pd.Series]:
    """Per month: the target weights of one fifth (cut within sectors)."""
    x = wf.validate.sector_rank(d[["score"]], [d["month"], d["sector"]])["score"]
    q = np.ceil(x * 5).clip(1, 5)
    out = {}
    for m, g in d[q == fifth].groupby("month"):
        w = g["mcap"] if weighting == "size" else pd.Series(1.0, index=g.index)
        out[m] = pd.Series((w / w.sum()).to_numpy(), index=g["symbol"].to_numpy())
    return out


def simulate(target: dict[pd.Period, pd.Series], full: pd.DataFrame, every: int) -> pd.DataFrame:
    """Hold one leg month by month; rebalance to the target every `every`
    months. Returns, per month of return: gross return, trading cost and
    one-way turnover. Indexed by the month the return is EARNED (t+1)."""
    ret = full.set_index(["month", "symbol"])["ret_next"]
    cap = full.set_index(["month", "symbol"])["mcap"]
    months = sorted(target)
    w = pd.Series(dtype=float)
    rows = {}
    for i, m in enumerate(months):
        traded = cost = 0.0
        if i % every == 0:
            new = target[m]
            change = new.sub(w, fill_value=0).abs()
            if i > 0:                                    # the first month only sets up
                c = wf.sf.size_cost(cap.reindex(pd.MultiIndex.from_product([[m], change.index]))
                                    .fillna(0).droplevel(0))
                traded, cost = change.sum() / 2, (change * c).sum()
            w = new
        r = ret.reindex(pd.MultiIndex.from_product([[m], w.index])).droplevel(0)
        gone = r.isna()
        r = r.fillna(0.0)
        rows[m + 1] = {"gross": (w * r).sum(), "cost": cost, "turnover": traded}
        # Drift: winners grow, losers shrink; a stock with no further return
        # (delisted) leaves, and its money is spread over the rest.
        grown = (w * (1 + r))[~gone]
        w = grown / grown.sum()
    return pd.DataFrame(rows).T


def universe(d: pd.DataFrame, weighting: str) -> pd.Series:
    """The benchmark: every stock the fifths were cut from, rebalanced each
    month at no cost (an index fund)."""
    w = d["mcap"] if weighting == "size" else pd.Series(1.0, index=d.index)
    r = (d["ret_next"] * w).groupby(d["month"]).sum() / w.groupby(d["month"]).sum()
    r.index = r.index + 1
    return r


def long_short(d: pd.DataFrame, full: pd.DataFrame, every: int, weighting: str = "equal") -> pd.DataFrame:
    long = simulate(targets(d, 5, weighting), full, every)
    short = simulate(targets(d, 1, weighting), full, every)
    out = pd.DataFrame({"gross": long["gross"] - short["gross"],
                        "cost": long["cost"] + short["cost"] + wf.sf.BORROW_FEE / 12,
                        "turnover": (long["turnover"] + short["turnover"]) / 2})
    out["net"] = out["gross"] - out["cost"]
    return out


def long_only(d: pd.DataFrame, full: pd.DataFrame, every: int, weighting: str) -> pd.DataFrame:
    """Q5 alone, judged against its own universe (active return)."""
    long = simulate(targets(d, 5, weighting), full, every)
    bench = universe(d, weighting).reindex(long.index)
    out = pd.DataFrame({"gross": long["gross"] - bench, "cost": long["cost"],
                        "turnover": long["turnover"], "Q5 net": long["gross"] - long["cost"],
                        "benchmark": bench})
    out["net"] = out["gross"] - out["cost"]
    return out


def stats(r: pd.DataFrame) -> dict:
    net = r["net"]
    curve = (1 + net).cumprod()
    return {"gross": r["gross"].mean(), "cost": r["cost"].mean(), "net": net.mean(),
            "net / year": (1 + net).prod() ** (12 / len(net)) - 1,
            "vol / year": net.std() * np.sqrt(12),
            "Sharpe (net)": net.mean() / net.std() * np.sqrt(12),
            "max drawdown": (curve / curve.cummax() - 1).min(),
            "turnover / year": r["turnover"].sum() / len(r) * 12}


def show(rows: dict[str, dict], ratio: str = "Sharpe (net)") -> pd.DataFrame:
    t = pd.DataFrame(rows).T.rename(columns={"Sharpe (net)": ratio})
    pct = lambda v: f"{v * 100:+.2f}"
    print(t.to_string(formatters={"gross": pct, "cost": lambda v: f"{v * 100:.2f}", "net": pct,
                                  "net / year": "{:+.1%}".format, "vol / year": "{:.1%}".format,
                                  ratio: "{:+.2f}".format, "max drawdown": "{:.1%}".format,
                                  "turnover / year": "{:.0%}".format}))
    return t


# ===========================================================================
# STEP 1 - MONTHLY OR QUARTERLY?
# ===========================================================================
def frequency(d: pd.DataFrame, full: pd.DataFrame) -> dict[str, pd.DataFrame]:
    wf.banner("STEP 1 - MONTHLY OR QUARTERLY? REBALANCING VS TRADING COSTS")
    big = d[d["mcap"] >= wf.sf.MICRO]
    runs, rows = {}, {}
    for uni, data in (("all stocks", d), ("no micro-caps", big)):
        for name, every in EVERY.items():
            r = long_short(data, full, every)
            runs[f"long-short, {uni}, {name}"] = r
            rows[f"{uni}, {name}"] = stats(r)
    print("Long-short, sector-neutral fifths, equal-weighted: Q5 minus Q1. Returns\n"
          f"{min(r.index)} to {max(r.index)} ({len(r)} months). gross, cost, net in % a month;\n"
          "cost includes the 2% yearly borrow fee. Turnover: one-way, per year, per\n"
          "leg. Quarterly: trade only in January, April, July and October.\n")
    show(rows)
    # Timing luck: quarterly from January is one of three possible schedules.
    print("\nThe same, starting in each of the three possible months (net, % a month):\n")
    luck = {}
    for uni, data in (("all stocks", d), ("no micro-caps", big)):
        months = sorted(data["month"].unique())
        for name, every in EVERY.items():
            luck[f"{uni}, {name}"] = {f"from {months[k]}": long_short(
                data[data["month"].isin(months[k:])], full, every)["net"].mean() for k in range(3)}
    print(pd.DataFrame(luck).T.to_string(float_format=lambda v: f"{v * 100:+.2f}"))
    if FREQ_NOTES:
        print(f"\nWhat to notice:\n{FREQ_NOTES}")
    return runs


# ===========================================================================
# STEP 2 - CLOSER TO REALITY
# ===========================================================================
def reality(d: pd.DataFrame, full: pd.DataFrame) -> dict[str, pd.DataFrame]:
    wf.banner("STEP 2 - CLOSER TO REALITY: NO MICRO-CAPS, LONG-ONLY, SIZE-WEIGHTED")
    big = d[d["mcap"] >= wf.sf.MICRO]
    runs, rows = {}, {}
    for name, every in EVERY.items():
        for label, weighting in (("equal-weighted", "equal"), ("size-weighted", "size")):
            r = long_only(big, full, every, weighting)
            runs[f"long-only, {label}, {name}"] = r
            rows[f"Q5 {label}, {name}"] = stats(r)
    print("Long-only: buy Q5 of the companies worth $300M or more, and compare with\n"
          "ALL of them held the same way (equal- or size-weighted, rebalanced\n"
          "monthly for free, like an index fund). gross / net = Q5 minus that\n"
          "benchmark, % a month; the ratio is the information ratio (active\n"
          "return / its volatility). Size-weighted is how a fund would hold it.\n")
    show(rows, ratio="info ratio")
    for label in ("equal-weighted", "size-weighted"):
        r = runs[f"long-only, {label}, quarterly"]
        print(f"\n  {label}, quarterly: Q5 earned {r['Q5 net'].mean() * 100:+.2f}% a month after costs; "
              f"the benchmark {r['benchmark'].mean() * 100:+.2f}%.")
    ic = wf.ic_series(big)
    print(f"\n  The score's within-sector IC among these companies: {ic.mean():+.3f} "
          f"(t {ic.mean() / wf.sf.newey_west_se(ic, 3):.1f}); among all stocks: {wf.ic_series(d).mean():+.3f}.")
    if REAL_NOTES:
        print(f"\nWhat to notice:\n{REAL_NOTES}")
    return runs


# ===========================================================================
# STEP 3 - IS IT JUST KNOWN FACTORS?
# ===========================================================================
def hac_ols(y: pd.Series, X: pd.DataFrame, lags: int = 3) -> pd.DataFrame:
    """OLS with Newey-West standard errors - P8's correction, for a
    regression: the residuals' neighbours may be correlated."""
    Xc = np.column_stack([np.ones(len(X)), X.to_numpy()])
    yv = y.to_numpy()
    beta, *_ = np.linalg.lstsq(Xc, yv, rcond=None)
    u = yv - Xc @ beta
    T = len(yv)
    xu = Xc * u[:, None]
    S = xu.T @ xu / T
    for lag in range(1, lags + 1):
        g = xu[lag:].T @ xu[:-lag] / T
        S += (1 - lag / (lags + 1)) * (g + g.T)
    inv = np.linalg.inv(Xc.T @ Xc / T)
    se = np.sqrt(np.diag(inv @ S @ inv / T))
    r2 = 1 - (u @ u) / ((yv - yv.mean()) @ (yv - yv.mean()))
    out = pd.DataFrame({"coef": beta, "NW t": beta / se}, index=["alpha", *X.columns])
    out.attrs["R2"] = r2
    return out


def known_factors(runs: dict[str, pd.DataFrame]) -> None:
    wf.banner("STEP 3 - IS IT JUST KNOWN FACTORS? REGRESSION ON FAMA-FRENCH 5 + MOMENTUM")
    f = pd.read_parquet(FRENCH)
    f.index = f.index.to_period("M")
    tests = {
        "long-short, all, quarterly": runs["long-short, all stocks, quarterly"]["net"],
        "long-short, no micro, quarterly": runs["long-short, no micro-caps, quarterly"]["net"],
        # long-only: the fund's own return over cash, after costs
        "Q5 size-weighted, quarterly": runs["long-only, size-weighted, quarterly"]["Q5 net"],
    }
    cols = {}
    for name, r in tests.items():
        y = r * 100
        if name.startswith("Q5"):
            y = y - f["RF"].reindex(y.index)
        both = pd.concat([y.rename("y"), f[FACTORS]], axis=1).dropna()
        res = hac_ols(both["y"], both[FACTORS])
        col = {}
        for k in res.index:
            col[k] = f"{res.loc[k, 'coef']:+.2f} ({res.loc[k, 'NW t']:+.1f})"
        col["R2"] = f"{res.attrs['R2']:.2f}"
        col["months"] = str(len(both))
        cols[name] = col
    print("Monthly net returns (%; long-only: minus the risk-free rate) regressed on\n"
          "French's factors (P7): coefficient (Newey-West t). alpha = what is left,\n"
          "% a month, after the exposures to the six known factors.\n")
    print(pd.DataFrame(cols).to_string())
    if FACTOR_NOTES:
        print(f"\nWhat to notice:\n{FACTOR_NOTES}")


# ===========================================================================
# STEP 4 - RISK, AND HOW SURE WE CAN BE
# ===========================================================================
def risk(runs: dict[str, pd.DataFrame]) -> None:
    wf.banner("STEP 4 - RISK, AND HOW SURE WE CAN BE")
    rows = {}
    for name in ("long-short, all stocks, quarterly", "long-short, no micro-caps, quarterly",
                 "long-only, size-weighted, quarterly"):
        net = runs[name]["net"]
        T = len(net)
        sr = net.mean() / net.std()                          # monthly
        se = np.sqrt((1 + sr ** 2 / 2) / T)                  # Lo (2002), monthly
        worst = net.idxmin()
        rows[name] = {"Sharpe / IR (yearly)": sr * np.sqrt(12),
                      "95% range": f"{(sr - 2 * se) * np.sqrt(12):+.2f} .. {(sr + 2 * se) * np.sqrt(12):+.2f}",
                      "months > 0": (net > 0).mean(),
                      "worst month": f"{net.min():+.1%} ({worst})",
                      "best month": f"{net.max():+.1%} ({net.idxmax()})"}
    t = pd.DataFrame(rows).T
    print("Net monthly returns (long-only: Q5 minus its size-weighted benchmark).\n"
          "95% range of the yearly Sharpe ratio: +-2 standard errors, Lo (2002).\n")
    print(t.to_string(formatters={"Sharpe / IR (yearly)": "{:+.2f}".format, "months > 0": "{:.0%}".format}))
    if RISK_NOTES:
        print(f"\nWhat to notice:\n{RISK_NOTES}")


def main() -> None:
    d, full = load()
    runs = frequency(d, full)
    runs.update(reality(d, full))
    known_factors(runs)
    risk(runs)
    pd.concat({k: v["net"] for k, v in runs.items()}, axis=1).to_parquet(wf.OUT / "backtest_net.parquet")


if __name__ == "__main__":
    main()
