"""
large_caps.py  (P9.7 - long-only, big companies only)
=====================================================
Allen's question after 9.6: what if we only BUY, and only big companies?
Reads the same files as backtest.py, plus P6's panel for the latest month.

    python large_caps.py 1e9     # companies worth $1B or more (Allen's choice)
    python large_caps.py 1e10    # $10B or more

    STEP 1  Two scores: weights learned from all stocks vs from big ones
    STEP 2  Long-only backtest among the big companies
    STEP 3  Is it just known factors? Fama-French 5 + momentum
    STEP 4  The portfolio at the end of September 2026

A caution before the numbers: this universe was chosen AFTER seeing 9.6's
results. It is a new hypothesis, tested on the same 44 months - one more
test on the same data. Read it as exploration, not as proof.
"""

from __future__ import annotations

import sys
import warnings

import numpy as np
import pandas as pd

import backtest as bt
import walk_forward as wf

BIG = float(sys.argv[1]) if len(sys.argv) > 1 else 1e9
CUT = f"${BIG / 1e9:g}B+"
# A (month, sector) group needs 10 companies here, not 30: only ~630 companies
# are worth $10B+, and Communication Services, Basic Materials and
# Utilities often have fewer than 30 - with 30 they would drop out entirely.
wf.validate.MIN_GROUP = 10
NOW = pd.Period("2026-09", "M")

# What to notice, written AFTER running.
SCORE_NOTES = (
    "  (Notes cover both runs, $1B+ and $10B+.)\n"
    "  -> Among big companies every factor is weaker. Learned on $1B+ stocks\n"
    "     the IC weights are 0.02-0.04 (all stocks: up to 0.100); low\n"
    "     volatility falls from 0.100 to 0.039 ($1B+) and 0.015 ($10B+).\n"
    "  -> The score's IC: +0.03 among $1B+ (t 1.5), ~+0.005 among $10B+\n"
    "     (t 0.2-0.5) - next to nothing.\n"
    "  -> Learning the weights from big companies only does not help (paired\n"
    "     t -0.8 at $1B, +0.5 at $10B): there is little to learn there."
)
LONG_NOTES = (
    "  -> All 8 versions trail their benchmark, at $1B and at $10B. Size-\n"
    "     weighted Q5 earned ~13-17% a year; holding all of them, 19.5-20.4%;\n"
    "     the whole market, 20.7%.\n"
    "  -> The benchmark itself says why: size-weighted (+19-20%) beat equal-\n"
    "     weighted (+12%) - the BIGGEST companies led 2023-2026. The score\n"
    "     leans to calm, cheap, profitable companies, away from them.\n"
    "  -> Equal-weighted versions lag least (-0.02 to -0.22% a month); size-\n"
    "     weighted ones up to -0.5%.\n"
    "  -> A Q5 Sharpe of ~1 looks good, but the benchmark's was higher: in a\n"
    "     strong market, almost any long portfolio of big stocks did well."
)
FACTOR_NOTES = (
    "  -> R2 0.73-0.94: market (beta 0.8-0.95) plus value (HML +0.1 to\n"
    "     +0.46) and profitability (RMW ~+0.2) tilts, some against momentum.\n"
    "  -> alpha -0.09 to -0.25% a month, never significant: no skill and no\n"
    "     anti-skill - just known tilts that lagged in these years."
)
NOW_NOTES = (
    "  -> Q5 takes ~20% of EVERY sector, so the portfolio is spread like the\n"
    "     market by sector; the highest scores happen to be health care\n"
    "     (profitable, calm companies in a sector full of loss-making\n"
    "     biotech).\n"
    "  -> This is what the rule would hold, printed for the record - not a\n"
    "     recommendation: STEP 2 shows the rule trailed simply holding all\n"
    "     of these companies."
)


def big_weights(d: pd.DataFrame) -> pd.DataFrame:
    """Each feature's monthly IC among the big companies only, then (walk-
    forward) the average over the months already known: the IC weights a
    big-company investor would have learned."""
    lab = d[(d["mcap"] >= BIG) & d["y"].notna()]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        ic = pd.DataFrame({m: lab.loc[i, wf.FEATURES].corrwith(lab.loc[i, "ret_next"], method="spearman")
                           for m, i in lab.groupby("month").groups.items()}).T
    return ic


def scores(d: pd.DataFrame) -> pd.DataFrame:
    """Walk-forward scores for every row: 'all-stock' (9.1) and 'big-only'."""
    fic_all = wf.feature_ic(d)
    fic_big = big_weights(d)
    out = pd.DataFrame(index=d.index, columns=["all-stock weights", "big-only weights"], dtype=float)
    for t, train, test in wf.walk(d):
        out.loc[test.index, "all-stock weights"] = test[wf.FEATURES] @ fic_all.loc[fic_all.index <= t - 1].mean()
        out.loc[test.index, "big-only weights"] = test[wf.FEATURES] @ fic_big.loc[fic_big.index <= t - 1].mean()
    out.attrs["w_all"] = fic_all.mean()
    out.attrs["w_big"] = fic_big.mean()
    return out


# ===========================================================================
# STEP 1 - TWO SCORES
# ===========================================================================
def compare_scores(d: pd.DataFrame, s: pd.DataFrame) -> None:
    wf.banner("STEP 1 - TWO SCORES: WEIGHTS LEARNED FROM ALL STOCKS VS FROM BIG ONES")
    w = pd.DataFrame({"all stocks": s.attrs["w_all"], f"{CUT} only": s.attrs["w_big"]})
    print("IC weights learned over 2021-01 .. 2026-08 (each feature's average monthly IC):\n")
    print(w.sort_values(f"{CUT} only", ascending=False).to_string(float_format=lambda v: f"{v:+.3f}"))
    big = d["mcap"] >= BIG
    rows, ics = {}, {}
    for name in s.columns:
        ic = wf.ic_series(d[big].assign(score=s.loc[big, name]))
        ics[name] = ic
        rows[name] = {f"IC among {CUT}": ic.mean(), "NW t": ic.mean() / wf.sf.newey_west_se(ic, 3),
                      "IC > 0": (ic > 0).mean()}
    diff = ics["big-only weights"] - ics["all-stock weights"]
    print(f"\nTest months {wf.TEST_FROM} .. 2026-08, scored among {CUT} companies only:\n")
    print(pd.DataFrame(rows).T.to_string(formatters={f"IC among {CUT}": "{:+.4f}".format,
                                                     "NW t": "{:+.1f}".format, "IC > 0": "{:.0%}".format}))
    print(f"\n  big-only minus all-stock, month by month: {diff.mean():+.4f} "
          f"(NW t {diff.mean() / wf.sf.newey_west_se(diff, 3):+.1f})")
    if SCORE_NOTES:
        print(f"\nWhat to notice:\n{SCORE_NOTES}")


# ===========================================================================
# STEP 2 - LONG-ONLY BACKTEST
# ===========================================================================
def long_only(d: pd.DataFrame, s: pd.DataFrame, full: pd.DataFrame) -> dict[str, pd.DataFrame]:
    wf.banner(f"STEP 2 - LONG-ONLY BACKTEST AMONG {CUT} COMPANIES")
    test = d[(d["month"] >= wf.TEST_FROM) & (d["mcap"] >= BIG)]
    runs, rows = {}, {}
    f = pd.read_parquet(bt.FRENCH)
    f.index = f.index.to_period("M")
    for score in s.columns:
        data = test.assign(score=s.loc[test.index, score])
        for name, every in bt.EVERY.items():
            for label, weighting in (("equal", "equal"), ("size", "size")):
                r = bt.long_only(data, full, every, weighting)
                key = f"{score}, {label}-weighted, {name}"
                runs[key] = r
                st = bt.stats(r)
                ex = r["Q5 net"] - f["RF"].reindex(r.index) / 100
                rows[key] = {"Q5 net / year": (1 + r["Q5 net"]).prod() ** (12 / len(r)) - 1,
                             "bench / year": (1 + r["benchmark"]).prod() ** (12 / len(r)) - 1,
                             "active net": st["net"], "info ratio": st["Sharpe (net)"],
                             "Q5 Sharpe": ex.mean() / ex.std() * np.sqrt(12),
                             "turnover / year": st["turnover / year"]}
    t = pd.DataFrame(rows).T
    print(f"Buy Q5 (best fifth within each sector) of the {CUT} companies; benchmark =\n"
          f"ALL {CUT} companies held the same way (equal- or size-weighted, free\n"
          "monthly rebalancing). Returns 2023-02 .. 2026-09 after P5's costs.\n"
          "active net = Q5 minus benchmark, % a month. Q5 Sharpe: over cash.\n")
    print(t.to_string(formatters={"Q5 net / year": "{:+.1%}".format, "bench / year": "{:+.1%}".format,
                                  "active net": lambda v: f"{v * 100:+.2f}", "info ratio": "{:+.2f}".format,
                                  "Q5 Sharpe": "{:+.2f}".format, "turnover / year": "{:.0%}".format}))
    mkt = (f["Mkt-RF"] + f["RF"]).reindex(r.index).dropna() / 100
    print(f"\n  For scale - the whole US market (French, {mkt.index.min()} .. {mkt.index.max()}): "
          f"{(1 + mkt).prod() ** (12 / len(mkt)) - 1:+.1%} a year.")
    if LONG_NOTES:
        print(f"\nWhat to notice:\n{LONG_NOTES}")
    return runs


# ===========================================================================
# STEP 3 - KNOWN FACTORS
# ===========================================================================
def known_factors(runs: dict[str, pd.DataFrame]) -> None:
    wf.banner("STEP 3 - IS IT JUST KNOWN FACTORS? FAMA-FRENCH 5 + MOMENTUM")
    f = pd.read_parquet(bt.FRENCH)
    f.index = f.index.to_period("M")
    cols = {}
    for key in [k for k in runs if k.endswith("quarterly")]:
        y = runs[key]["Q5 net"] * 100 - f["RF"].reindex(runs[key].index)
        both = pd.concat([y.rename("y"), f[bt.FACTORS]], axis=1).dropna()
        res = bt.hac_ols(both["y"], both[bt.FACTORS])
        col = {k: f"{res.loc[k, 'coef']:+.2f} ({res.loc[k, 'NW t']:+.1f})" for k in res.index}
        col["R2"] = f"{res.attrs['R2']:.2f}"
        cols[key.replace(", quarterly", "")] = col
    print("Quarterly versions: Q5's monthly net return minus cash (%), regressed on\n"
          "French's factors. coefficient (Newey-West t); alpha in % a month.\n")
    print(pd.DataFrame(cols).to_string())
    if FACTOR_NOTES:
        print(f"\nWhat to notice:\n{FACTOR_NOTES}")


# ===========================================================================
# STEP 4 - THE PORTFOLIO NOW
# ===========================================================================
def portfolio_now(d: pd.DataFrame) -> None:
    wf.banner("STEP 4 - THE PORTFOLIO AT THE END OF SEPTEMBER 2026")
    p = pd.read_parquet(wf.sf.PANEL)
    p = p[(p["month"] == NOW) & p["in_study"] & p["price_1"] & p["mcap"].notna()
          & p["sector"].notna() & ~p["glitch"]]
    sig = pd.read_parquet(wf.sf.DAILY, columns=["symbol", "month", "volatility_12m", "max_day_1m"])
    p = p.merge(sig, on=["symbol", "month"], how="left").reset_index(drop=True)
    # Features ranked within sector among ALL stocks, as in training (9.1)...
    wf.validate.MIN_GROUP = 30
    x = (wf.validate.sector_rank(p[wf.FEATURES] * wf.sf.DIRECTION, [p["month"], p["sector"]]) - 0.5).fillna(0.0)
    wf.validate.MIN_GROUP = 10
    w = big_weights(d).mean()                       # every month whose label is known (to 2026-08)
    p["score"] = x @ w
    # ... then Q5 cut within sector among the big companies only.
    b = p[p["mcap"] >= BIG].reset_index(drop=True)
    r = wf.validate.sector_rank(b[["score"]], [b["month"], b["sector"]])["score"]
    q5 = b[np.ceil(r * 5).clip(1, 5) == 5].copy()
    names = pd.read_parquet(wf.ROOT / "data" / "p6" / "profiles.parquet")
    key = "symbol" if "symbol" in names.columns else names.columns[0]
    q5["name"] = q5["ticker"].map(names.drop_duplicates(key).set_index(key)["companyName"]).str.slice(0, 30)
    q5["weight (equal)"] = 1 / len(q5)
    print(f"Big-only weights, Q5 within sector among {len(b)} companies worth {CUT} at the end of\n"
          f"{NOW}: {len(q5)} stocks, equal-weighted ({1 / len(q5):.2%} each). By sector:\n")
    sec = pd.DataFrame({"Q5 stocks": q5["sector"].value_counts(),
                        f"{CUT} companies": b["sector"].value_counts()})
    print(sec.sort_values(f"{CUT} companies", ascending=False).to_string())
    top = q5.sort_values("score", ascending=False)
    top["mcap $B"] = (top["mcap"] / 1e9).round(1)
    print("\nAll Q5 holdings, highest score first:\n")
    print(top[["ticker", "name", "sector", "mcap $B", "score"]].to_string(
        index=False, float_format=lambda v: f"{v:+.3f}"))
    if NOW_NOTES:
        print(f"\nWhat to notice:\n{NOW_NOTES}")


def main() -> None:
    d = pd.read_parquet(wf.OUT / "xy.parquet")
    s = scores(d)
    compare_scores(d, s)
    _, full = bt.load()
    runs = long_only(d, s, full)
    known_factors(runs)
    portfolio_now(d)


if __name__ == "__main__":
    main()
