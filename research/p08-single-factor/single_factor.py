"""
single_factor.py  (P8 - Phase 1's single-factor study, redone on monthly data)
============================================================================
Reads P6's monthly panel and P7's daily signals - no API calls.

    python single_factor.py

    8.1  Measure the IC properly
      STEP 1  The 18 factors: what each one is, and how many stocks have it
      STEP 2  Raw vs sector-neutral IC, next to Phase 1's (P2, P3)
      STEP 3  Honest t-stats: Newey-West
      STEP 4  Is it stable? Year by year, 2023 on, without micro-caps
    8.2  What would each factor have earned?
      STEP 5  Fifths: does return rise from Q1 to Q5?
      STEP 6  Where the spread comes from: long vs short leg, size, period
      STEP 7  Turnover and trading costs: what is left after paying
    8.3  How long does a signal last?
      STEP 8  Decay: an OLD signal against next month's return
      STEP 9  Longer horizons: 1 to 12 months ahead - where Newey-West matters
      STEP 10 Phase 1 vs Phase 2: the report card

Same machinery as P6.4: each month, rank the factor and next month's return
(within the month for RAW, within (month, sector) for NEUTRAL, as P3) and
take their correlation. One IC per month, 68 months.

8.2 turns each factor into portfolios: every month, split every sector into
fifths by the factor (Q5 = best by theory), hold each fifth equal-weighted
for a month. Every fifth then has the same sector mix (P3, P5).
"""

from __future__ import annotations

import sys
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(ROOT / "research" / "p06-data"))
import validate  # noqa: E402  (P6.4's within-group ranking)

PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
DAILY = ROOT / "data" / "p7" / "panel_price_signals.parquet"
OUT = ROOT / "data" / "p8"
CLEAN_FROM = pd.Period("2023-01", "M")   # exits complete from here (P6)
MICRO = 300e6
# P5's one-way trading cost by market cap (spread + market impact), and a
# yearly fee for borrowing the shorted stocks.
SIZE_COST = [(10e9, 0.0005), (2e9, 0.0015), (300e6, 0.0040), (0, 0.0150)]  # (min cap, cost)
BORROW_FEE = 0.02
LAGS = [0, 1, 3, 6, 12]       # 8.3: how many months old the signal is
HORIZONS = [1, 3, 6, 12]      # 8.3: how many months of return it predicts

# Every factor: (family, direction, what it measures). Direction as P2:
# +1 = higher is better, -1 = lower is better.
FACTORS = {
    "return_on_capital":   ("Quality",  +1, "operating profit / capital invested"),
    "roa":                 ("Quality",  +1, "net income / total assets"),
    "gross_profitability": ("Quality",  +1, "gross profit / total assets"),
    "fcf_margin":          ("Quality",  +1, "free cash flow / revenue"),
    "profitable":          ("Quality",  +1, "net income > 0 (yes/no)"),
    "earnings_yield":      ("Value",    +1, "earnings / market cap"),
    "book_to_market":      ("Value",    +1, "book equity / market cap"),
    "sales_to_price":      ("Value",    +1, "revenue / market cap"),
    "dividend_yield":      ("Value",    +1, "dividends / market cap"),
    "share_issuance":      ("Invest",   -1, "change in shares outstanding"),
    "asset_growth":        ("Invest",   -1, "growth of total assets"),
    "altman_z":            ("Safety",   +1, "bankruptcy-risk score"),
    "leverage":            ("Safety",   -1, "total assets / equity"),
    "size":                ("Safety",   -1, "log market cap"),
    "momentum_12_1":       ("Price",    +1, "return over 12 months, skipping the last"),
    "reversal_1m":         ("Price",    -1, "last month's return"),
    "volatility_12m":      ("Price",    -1, "std of daily returns, 12 months"),
    "max_day_1m":          ("Price",    -1, "biggest one-day gain last month"),
}
NAMES = list(FACTORS)
DIRECTION = pd.Series({k: v[1] for k, v in FACTORS.items()})

# Phase 1 (P3 output.log, yearly Kaggle data 2014-2018): raw and
# within-sector IC. Blank = Phase 1 could not measure it.
PHASE1 = pd.DataFrame({
    "return_on_capital": (0.160, 0.153), "roa": (0.150, 0.145),
    "gross_profitability": (0.061, 0.071), "fcf_margin": (0.166, 0.126),
    "profitable": (0.169, 0.131), "earnings_yield": (0.156, 0.138),
    "book_to_market": (-0.008, -0.043), "sales_to_price": (0.001, -0.002),
    "dividend_yield": (0.115, 0.081), "share_issuance": (0.128, 0.105),
    "asset_growth": (-0.026, -0.033), "altman_z": (0.116, 0.121),
    "leverage": (-0.087, -0.032), "size": (-0.145, -0.139),
    "momentum_12_1": (0.053, 0.035),
}, index=["P1 raw", "P1 neutral"]).T

# What to notice, written AFTER running.
COVERAGE_NOTES = (
    "  -> Every factor covers 92% or more of the eligible company-months, so\n"
    "     the ICs below are measured on nearly the same stocks."
)
NEUTRAL_NOTES = (
    "  -> Phase 1's ORDER holds: the profit measures (return on capital, ROA,\n"
    "     earnings yield, FCF margin, profitable) are still one tight group at\n"
    "     the top, at about 2/3 of their yearly size; share issuance and\n"
    "     dividend yield follow; book-to-market and asset growth are still ~0;\n"
    "     size and leverage still point the 'wrong' way (big and leveraged\n"
    "     did better). Out of sample, new data source, new frequency.\n"
    "  -> NEW at the top: low volatility and low max day, the two daily-price\n"
    "     signals Phase 1 could not build (P7).\n"
    "  -> CHANGED: Altman Z fell from one of the best (+0.121) to +0.032.\n"
    "     Sales-to-price rose from 0 to +0.034 (mostly 2021, STEP 4).\n"
    "  -> 'kept' is lower than in Phase 1 (~78% vs ~95% for the profit\n"
    "     measures): month to month, whole sectors win and lose, so more of\n"
    "     the raw IC is sector bets. The neutral IC is the cleaner number."
)
NW_NOTES = (
    "  -> My prediction was WRONG: the t-stats were not too high. The factor\n"
    "     VALUES change slowly, but the IC is about next month's RETURNS, and\n"
    "     those are new every month - so this month's IC says almost nothing\n"
    "     about next month's (autocorrelation about 0). Newey-West only bites\n"
    "     where the IC itself is sticky: Altman Z (+0.21), asset growth\n"
    "     (+0.25), leverage (+0.15) - and there it does lower |t|.\n"
    "  -> Where the autocorrelation is negative (size -0.23: a good month\n"
    "     tends to follow a bad one), Newey-West RAISES t.\n"
    "  -> Either way the verdict is the same: 13 factors are far from luck,\n"
    "     and book-to-market, asset growth and short-term reversal are noise.\n"
    "  -> It will matter in 8.3: predicting 3, 6 or 12 months ahead, the\n"
    "     return windows OVERLAP, and neighbouring ICs share most of their\n"
    "     months - that is the case Newey-West was made for."
)
DECAY_NOTES = (
    "  -> Fundamental signals are SLOW: a 6-month-old value keeps ~90% of the\n"
    "     fresh IC, a year-old one 85-90%. Rebalancing them monthly buys\n"
    "     almost nothing; quarterly or even yearly loses little.\n"
    "  -> Low volatility is slow too (85% at 6 months).\n"
    "  -> Max day fades faster, but a 3-month-old value still keeps 84%\n"
    "     (+0.072). Its monthly turnover of 55% killed it in STEP 7 - traded\n"
    "     quarterly it could survive. A question for P9.\n"
    "  -> Momentum keeps 78% at 6 months, 60% at 12.\n"
    "  -> Altman Z keeps 94% at 6 months, 77% at 12."
)
HORIZON_NOTES = (
    "  -> THIS is where Newey-West matters. At 1 month the ICs are not\n"
    "     autocorrelated (+0.03, STEP 3); at 3, 6, 12 months they are +0.59,\n"
    "     +0.74, +0.85, because neighbouring windows share most of their\n"
    "     months. Plain t-stats explode (earnings yield 12m: t 30) and\n"
    "     Newey-West brings them back (12.5). Altman Z at 12 months: plain\n"
    "     t 5.0 looks real, Newey-West 1.8 says it is not.\n"
    "  -> Even NW is optimistic at 12 months: 57 overlapping windows hold\n"
    "     fewer than 5 independent years.\n"
    "  -> The IC grows with the horizon (ROA 0.082 -> 0.179): signals that\n"
    "     barely decay keep adding up. At 12 months it is comparable with\n"
    "     Phase 1's YEARLY IC - and higher (return on capital 0.182 vs\n"
    "     0.153). The 'monthly IC is only 2/3 of Phase 1' in STEP 2 was the\n"
    "     horizon, not a weaker signal."
)
CARD_NOTES = (
    "  -> CONFIRMED, strong and cheap to trade: the five profit measures,\n"
    "     share issuance - and low volatility, new. Large NW t, positive in\n"
    "     every year, about half left without micro-caps, net +0.7 to\n"
    "     +1.1% a month, slow (~90% kept after 6 months).\n"
    "  -> WORKS, WITH A CATCH: max day (needs slower trading), momentum\n"
    "     (mostly small companies, 24% turnover), dividend yield (really a\n"
    "     payer / non-payer split), gross profitability (weak), sales-to-\n"
    "     price (0 in Phase 1; here, mostly 2021).\n"
    "  -> CHANGED: Altman Z, from one of Phase 1's best to micro-cap only.\n"
    "  -> NOTHING, in both phases: book-to-market, asset growth; short-term\n"
    "     reversal costs a fortune to trade.\n"
    "  -> 'WRONG' WAY, in both phases: size and leverage - big and\n"
    "     leveraged companies did better, against the textbook.\n"
    "  -> For P9: about 10 factors are worth combining; most are slow, so\n"
    "     the rebalancing frequency is a real choice, not just monthly."
)
FIFTHS_NOTES = (
    "  -> Not a staircase but a CLIFF: Q1 is about 1% a month below average,\n"
    "     while Q2 to Q5 sit within about half a point of each other. The\n"
    "     factors mostly say which stocks to AVOID - as in Phase 1 (P5).\n"
    "  -> Mean vs median tells two kinds of factor apart:\n"
    "     - profit measures and low volatility: the median spread is LARGER\n"
    "       (+2.6 to +4.1%) - the typical stock in Q1 does badly, and a few\n"
    "       lottery winners there only soften the mean. Robust.\n"
    "     - asset growth: a mean spread (+0.85, NW t 2.8) but a median one of\n"
    "       ~0 (+0.10) - a handful of huge winners. That is why its IC (8.1,\n"
    "       ranks) is ~0. Book-to-market is now ~0 both ways (+0.38 / -0.15).\n"
    "  -> Size: the median small stock lost 2.51% a month to the median big\n"
    "     one; lottery winners make the mean gap only -0.71%."
)
LEGS_NOTES = (
    "  -> The SHORT leg is most of the money: for the profit measures, share\n"
    "     issuance and low volatility, 3/4 of Q5-Q1 comes from Q1 being bad,\n"
    "     and Q1 is full of micro-caps - the hardest stocks to short.\n"
    "  -> Without micro-caps the spreads about halve (as the IC did in 8.1).\n"
    "  -> Size-weighted, profit and low volatility hold up (+1.2 to +1.6%):\n"
    "     among big companies too, calm and profitable beat jumpy and\n"
    "     unprofitable. Value (book-to-market +0.21, sales-to-price +0.37)\n"
    "     nearly vanishes: value is a small-company story here.\n"
    "  -> Momentum is strongest since 2023 (+1.19%); Altman Z only works in\n"
    "     micro-caps (-0.36% without them)."
)
COST_NOTES = (
    "  -> Fundamental factors trade slowly: 5-10% of a fifth changes a month\n"
    "     (a stock stays 1-2 years), costing ~0.25% a month. The profit\n"
    "     measures, low volatility and share issuance keep +0.7 to +1.1% a\n"
    "     month net, Sharpe 0.6-0.8 - but NW t only 1.4 to 2.1 each.\n"
    "  -> Price signals trade fast: momentum 24% a month (net +0.12, t 0.3),\n"
    "     max day 52% (net -0.2: costs eat it all), short-term reversal 75%+\n"
    "     (net -2.2%). A good IC is not enough - it has to survive trading.\n"
    "  -> Long-only, Q5 after costs beats the average by ~0.2-0.5% a month\n"
    "     for the profit and value measures (3-6% a year).\n"
    "  -> Still optimistic: the shorts are mostly micro-caps, where 2% a\n"
    "     year to borrow is cheap and some cannot be borrowed at all.\n"
    "  -> Q5-Q1 here is higher than in STEP 5 because it starts in February\n"
    "     2021: January 2021 (the meme-stock rally) cost the ROA spread 5.1%."
)
STABLE_NOTES = (
    "  -> The profit measures, low volatility, max day, share issuance and\n"
    "     dividend yield are positive in EVERY year, 2021 to 2026, and their\n"
    "     2023+ values are about the same as the full period: the slightly\n"
    "     biased 2021-2022 (P6) do not drive them.\n"
    "  -> Altman Z depends on the period AND the size: -0.035 in 2021, about\n"
    "     +0.05 since 2023, and -0.009 without micro-caps. It only says which\n"
    "     tiny companies are in trouble.\n"
    "  -> Momentum had one bad year (2021) and +0.059 since 2023, but only\n"
    "     +0.021 without micro-caps - which is why French's value-weighted\n"
    "     momentum (big companies) made almost nothing (P7).\n"
    "  -> Without micro-caps every IC roughly halves; low volatility stays on\n"
    "     top (+0.057), sales-to-price holds up best (+0.044, its only factor\n"
    "     that does not shrink).\n"
    "  -> Size: bigger beat smaller in all 6 years. The 2021-2026 market was\n"
    "     led by large companies; the small-cap premium did not show up."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def load() -> pd.DataFrame:
    p = pd.read_parquet(PANEL)
    p = p[p["eligible"]]
    d = pd.read_parquet(DAILY, columns=["symbol", "month", "volatility_12m", "max_day_1m"])
    return p.merge(d, on=["symbol", "month"], how="left")


def monthly_ic(e: pd.DataFrame, neutral: bool) -> pd.DataFrame:
    """One Rank IC per month and factor. RAW ranks every stock against the
    whole month; NEUTRAL ranks it only against its own sector (P3)."""
    keys = [e["month"], e["sector"]] if neutral else [e["month"]]
    x = validate.sector_rank(e[NAMES] * DIRECTION, keys)
    y = validate.sector_rank(e[["ret_next"]], keys)["ret_next"]
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        return pd.DataFrame({m: x.loc[i].corrwith(y.loc[i], method="spearman")
                             for m, i in e.groupby("month").groups.items()}).T[NAMES]


# ===========================================================================
# STEP 1 - THE 18 FACTORS
# ===========================================================================
def coverage(e: pd.DataFrame) -> None:
    banner("STEP 1 - THE 18 FACTORS: WHAT EACH ONE IS, AND HOW MANY STOCKS HAVE IT")
    print(f"Eligible company-months: {len(e):,} over {e['month'].nunique()} months "
          f"({e['month'].min()} to {e['month'].max()}), "
          f"{len(e) / e['month'].nunique():,.0f} companies a month on average.\n")
    t = pd.DataFrame({
        "family": [FACTORS[n][0] for n in NAMES],
        "better": ["higher" if FACTORS[n][1] > 0 else "lower" for n in NAMES],
        "has it": e[NAMES].notna().mean().to_numpy(),
        "measures": [FACTORS[n][2] for n in NAMES],
    }, index=NAMES)
    print(t.to_string(formatters={"has it": "{:.0%}".format}))
    if COVERAGE_NOTES:
        print(f"\nWhat to notice:\n{COVERAGE_NOTES}")


# ===========================================================================
# STEP 2 - RAW VS SECTOR-NEUTRAL
# ===========================================================================
def raw_vs_neutral(raw: pd.DataFrame, neutral: pd.DataFrame) -> None:
    banner("STEP 2 - RAW VS SECTOR-NEUTRAL IC, NEXT TO PHASE 1'S")
    t = pd.DataFrame({"raw IC": raw.mean(), "neutral IC": neutral.mean()})
    # "kept": how much of the raw IC survives inside sectors (P3). Only
    # meaningful when the raw IC is clearly away from zero.
    t["kept"] = (t["neutral IC"] / t["raw IC"]).where(t["raw IC"].abs() >= 0.02)
    t["months > 0"] = (neutral > 0).mean()
    t = t.join(PHASE1)
    t = t.sort_values("neutral IC", ascending=False)
    print("Mean monthly Rank IC with NEXT month's return, theory's direction.\n"
          "Phase 1 (P1) columns: the same factor on YEARLY data, 2014-2018.\n")
    print(t.to_string(formatters={
        "raw IC": "{:+.3f}".format, "neutral IC": "{:+.3f}".format,
        "kept": lambda v: "" if pd.isna(v) else f"{v:.0%}",
        "months > 0": "{:.0%}".format,
        "P1 raw": lambda v: "" if pd.isna(v) else f"{v:+.3f}",
        "P1 neutral": lambda v: "" if pd.isna(v) else f"{v:+.3f}"}))
    print("\n  A monthly IC is smaller than a yearly one by nature: one month's\n"
          "  return is mostly noise. Compare the ORDER of the factors, not the size.")
    if NEUTRAL_NOTES:
        print(f"\nWhat to notice:\n{NEUTRAL_NOTES}")


# ===========================================================================
# STEP 3 - HONEST T-STATS: NEWEY-WEST
# ===========================================================================
def newey_west_se(x: pd.Series, lags: int) -> float:
    """Standard error of the mean of x when neighbouring values are correlated.

    The ordinary one, std / sqrt(T), assumes 68 independent months. If a high
    IC this month means a high IC next month too, there are fewer independent
    months than that. Newey-West (1987) adds the covariances with the
    previous 1..lags months, each with a weight that shrinks to zero:

        var = gamma_0 + 2 * sum_{l=1..L} (1 - l / (L + 1)) * gamma_l
        se  = sqrt(var / T)

    gamma_l is the covariance between x and x shifted by l months.
    """
    x = x.dropna().to_numpy()
    T = len(x)
    d = x - x.mean()
    var = d @ d / T
    for lag in range(1, lags + 1):
        gamma = d[lag:] @ d[:-lag] / T
        var += 2 * (1 - lag / (lags + 1)) * gamma
    return np.sqrt(var / T)


def honest_t(neutral: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 3 - HONEST T-STATS: NEWEY-WEST")
    T = len(neutral)
    lags = int(4 * (T / 100) ** (2 / 9))     # the usual rule of thumb: 3 for 68 months
    rows = {}
    for f in NAMES:
        ic = neutral[f].dropna()
        rows[f] = {"neutral IC": ic.mean(),
                   "IC autocorr": ic.autocorr(1),
                   "plain t": ic.mean() / (ic.std(ddof=0) / np.sqrt(len(ic))),
                   f"NW t (lag {lags})": ic.mean() / newey_west_se(ic, lags),
                   "NW t (lag 12)": ic.mean() / newey_west_se(ic, 12)}
    t = pd.DataFrame(rows).T.sort_values(f"NW t (lag {lags})", ascending=False)
    print(f"{T} monthly ICs per factor. 'IC autocorr': correlation of this month's IC\n"
          "with last month's. Lag 12 is a stricter check: a year of memory.\n")
    print(t.to_string(formatters={"neutral IC": "{:+.3f}".format, "IC autocorr": "{:+.2f}".format,
                                  "plain t": "{:+.1f}".format, f"NW t (lag {lags})": "{:+.1f}".format,
                                  "NW t (lag 12)": "{:+.1f}".format}))
    print("\n  |t| above 2: unlikely to be luck (about 5% chance if the true IC were 0).")
    if NW_NOTES:
        print(f"\nWhat to notice:\n{NW_NOTES}")
    return t


# ===========================================================================
# STEP 4 - IS IT STABLE?
# ===========================================================================
def stability(e: pd.DataFrame, neutral: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 4 - IS IT STABLE? YEAR BY YEAR, 2023 ON, WITHOUT MICRO-CAPS")
    by_year = neutral.groupby(neutral.index.year).mean().T
    by_year.columns = [str(y) for y in by_year.columns]
    t = by_year
    t["years > 0"] = (by_year > 0).sum(axis=1).astype(str) + f"/{by_year.shape[1]}"
    t["2023+"] = neutral[neutral.index >= CLEAN_FROM].mean()
    t["no micro"] = monthly_ic(e[e["mcap"] >= MICRO], neutral=True).mean()
    t = t.loc[neutral.mean().sort_values(ascending=False).index]
    print("Mean within-sector IC by calendar year (2026: January to August).\n"
          "'2023+': the period with complete exits (P6). 'no micro': companies\n"
          f"worth ${MICRO / 1e6:.0f}M or more only.\n")
    num = [c for c in t.columns if c != "years > 0"]
    print(t.to_string(formatters={c: "{:+.3f}".format for c in num}))
    if STABLE_NOTES:
        print(f"\nWhat to notice:\n{STABLE_NOTES}")
    return t


# ===========================================================================
# 8.2 - PORTFOLIOS
# ===========================================================================
def fifths(e: pd.DataFrame, names: list[str] = NAMES) -> pd.DataFrame:
    """Each stock's fifth (1-5) on every factor, cut within (month, sector)."""
    ranks = validate.sector_rank(e[names] * DIRECTION[names], [e["month"], e["sector"]])
    return np.ceil(ranks * 5).clip(1, 5)


def even_factors(q: pd.DataFrame) -> list[str]:
    """Factors whose fifths really are fifths. Tied values share a rank, so a
    factor that is mostly ties cannot be cut into five: 57% of companies pay
    no dividend, and 'profitable' is only 0 or 1 - their 'fifths' hold from
    5% to 35% of the stocks. Their portfolios would compare odd groups (the
    tie trap of P2, P3 and P7, a fourth time). Their IC (8.1) is still fine."""
    share = q.apply(lambda c: c.value_counts(normalize=True)).fillna(0)
    return [f for f in q.columns if share[f].min() >= 0.15]


def fifth_returns(e: pd.DataFrame, q: pd.DataFrame, weight: pd.Series | None = None
                  ) -> dict[str, pd.DataFrame]:
    """Per factor: month x (1..5, 'all') mean return next month. 'all' is the
    universe the fifths were cut from - the market they are compared with.
    Equal-weighted, or weighted by `weight` (market cap)."""
    w = pd.Series(1.0, index=e.index) if weight is None else weight
    out = {}
    for f in q.columns:
        g = pd.DataFrame({"month": e["month"], "fifth": q[f], "rw": e["ret_next"] * w, "w": w})
        g = g[g["fifth"].notna() & g["rw"].notna()]
        by = g.groupby(["month", "fifth"])[["rw", "w"]].sum()
        by = (by["rw"] / by["w"]).unstack()
        whole = g.groupby("month")[["rw", "w"]].sum()
        by["all"] = whole["rw"] / whole["w"]
        out[f] = by
    return out


# ===========================================================================
# STEP 5 - FIFTHS
# ===========================================================================
def fifth_table(e: pd.DataFrame, q: pd.DataFrame, r: dict[str, pd.DataFrame],
                dropped: list[str]) -> pd.DataFrame:
    banner("STEP 5 - FIFTHS: DOES RETURN RISE FROM Q1 TO Q5?")
    print(f"Left out, mostly ties so no real fifths: {', '.join(dropped)}.\n")
    rows = {}
    for f in r:
        by = r[f]
        excess = by[[1, 2, 3, 4, 5]].sub(by["all"], axis=0).mean()
        ls = by[5] - by[1]
        g = pd.DataFrame({"month": e["month"], "fifth": q[f], "r": e["ret_next"]}).dropna()
        med = g.groupby(["month", "fifth"])["r"].median().unstack()
        rows[f] = {**{f"Q{k}": excess[k] for k in range(1, 6)},
                   "Q5-Q1": ls.mean(), "NW t": ls.mean() / newey_west_se(ls, 3),
                   "median Q5-Q1": (med[5] - med[1]).mean(),
                   "steps up": f"{int((excess.diff().dropna() > 0).sum())}/4",
                   "months > 0": (ls > 0).mean()}
    t = pd.DataFrame(rows).T.sort_values("Q5-Q1", ascending=False)
    print("Each fifth's average monthly return MINUS the equal-weighted average of all\n"
          "the stocks ranked (% a month). Q5 = best by theory. 'steps up': how many\n"
          "of the 4 steps Q1->Q2->...->Q5 go up (4/4 = a perfect staircase).\n"
          "'median Q5-Q1': the same with each fifth's MEDIAN stock - what a typical\n"
          "stock did, without the few huge winners (P5).\n")
    pct = lambda v: f"{v * 100:+.2f}"
    print(t.to_string(formatters={**{f"Q{k}": pct for k in range(1, 6)}, "Q5-Q1": pct,
                                  "median Q5-Q1": pct,
                                  "NW t": "{:+.1f}".format, "months > 0": "{:.0%}".format}))
    if FIFTHS_NOTES:
        print(f"\nWhat to notice:\n{FIFTHS_NOTES}")
    return t


# ===========================================================================
# STEP 6 - WHERE THE SPREAD COMES FROM
# ===========================================================================
def legs(e: pd.DataFrame, r: dict[str, pd.DataFrame]) -> pd.DataFrame:
    banner("STEP 6 - WHERE THE SPREAD COMES FROM: LONG VS SHORT LEG, SIZE, PERIOD")
    names = list(r)
    big = e[e["mcap"] >= MICRO]
    r_big = fifth_returns(big, fifths(big, names))             # fifths re-cut without micro-caps
    r_vw = fifth_returns(e, fifths(e, names), weight=e["mcap"])  # same fifths, size-weighted
    rows = {}
    for f in names:
        by = r[f]
        rows[f] = {"long leg": (by[5] - by["all"]).mean(),
                   "short leg": (by["all"] - by[1]).mean(),
                   "Q5-Q1": (by[5] - by[1]).mean(),
                   "2023+": (by[5] - by[1])[by.index >= CLEAN_FROM].mean(),
                   "no micro": (r_big[f][5] - r_big[f][1]).mean(),
                   "size-weighted": (r_vw[f][5] - r_vw[f][1]).mean()}
    t = pd.DataFrame(rows).T.sort_values("Q5-Q1", ascending=False)
    print("% a month. long leg = Q5 minus all; short leg = all minus Q1 (what\n"
          "shorting Q1 earns); they add up to Q5-Q1. 'no micro': fifths re-cut\n"
          f"among companies worth ${MICRO / 1e6:.0f}M+. 'size-weighted': the same fifths, each\n"
          "stock weighted by market cap, as French does (P7).\n")
    print(t.to_string(float_format=lambda v: f"{v * 100:+.2f}"))
    if LEGS_NOTES:
        print(f"\nWhat to notice:\n{LEGS_NOTES}")
    return t


# ===========================================================================
# STEP 7 - TURNOVER AND TRADING COSTS
# ===========================================================================
def size_cost(mcap: pd.Series) -> pd.Series:
    cost = pd.Series(SIZE_COST[-1][1], index=mcap.index)
    for floor, c in reversed(SIZE_COST[:-1]):
        cost[mcap >= floor] = c
    return cost


def leg_trading(e: pd.DataFrame, member: pd.Series) -> pd.DataFrame:
    """One equal-weighted fifth, rebalanced monthly: per month, the share of
    it that is new (one-way turnover) and the cost of trading in and out.

    A stock that enters is bought at 1/n of the leg; one that leaves is sold
    at 1/n of last month's leg. Kept stocks are not traded - a small
    understatement (their weights drift; P5 counted that, P9 will too).
    Stocks that leave because they delisted are counted as sold: a little
    conservative."""
    cur = pd.DataFrame({"symbol": e["symbol"], "month": e["month"],
                        "cost": size_cost(e["mcap"].fillna(0))})[member.to_numpy()]
    n = cur.groupby("month").size()
    prev = cur.assign(month=cur["month"] + 1)              # last month's members, moved on
    both = cur.merge(prev[["symbol", "month"]], on=["symbol", "month"], how="left", indicator=True)
    bought = both[both["_merge"] == "left_only"]
    left = prev.merge(cur[["symbol", "month"]], on=["symbol", "month"], how="left", indicator=True)
    sold = left[left["_merge"] == "left_only"]
    t = pd.DataFrame({"n": n,
                      "turnover": bought.groupby("month").size().reindex(n.index, fill_value=0) / n,
                      "buy cost": bought.groupby("month")["cost"].sum().reindex(n.index, fill_value=0) / n,
                      "sell cost": sold.groupby("month")["cost"].sum().reindex(n.index, fill_value=0)
                      / n.shift(1).reindex(n.index)})
    t["cost"] = t["buy cost"] + t["sell cost"]
    return t.iloc[1:]                                      # the first month is the setup


def costs(e: pd.DataFrame, q: pd.DataFrame, r: dict[str, pd.DataFrame]) -> pd.DataFrame:
    banner("STEP 7 - TURNOVER AND TRADING COSTS: WHAT IS LEFT AFTER PAYING")
    ok = e["ret_next"].notna()
    rows = {}
    for f in r:
        long = leg_trading(e[ok], (q[f] == 5)[ok])
        short = leg_trading(e[ok], (q[f] == 1)[ok])
        by = r[f].loc[long.index]
        ls = by[5] - by[1]
        net = ls - long["cost"] - short["cost"] - BORROW_FEE / 12
        long_net = by[5] - by["all"] - long["cost"]
        rows[f] = {"Q5 turnover": long["turnover"].mean(), "Q1 turnover": short["turnover"].mean(),
                   "Q5-Q1": ls.mean(), "trading": (long["cost"] + short["cost"]).mean(),
                   "net": net.mean(), "net NW t": net.mean() / newey_west_se(net, 3),
                   "net Sharpe": net.mean() / net.std() * np.sqrt(12),
                   "Q5 net vs all": long_net.mean()}
    t = pd.DataFrame(rows).T.sort_values("net", ascending=False)
    print("Monthly rebalancing from February 2021 (January sets up the portfolios).\n"
          "turnover = share of the fifth replaced each month.\n"
          "trading = cost of both legs (P5's costs: 0.05% for companies over $10B ...\n"
          f"1.5% under $300M, each way). net = Q5-Q1 - trading - {BORROW_FEE:.0%} a year to borrow\n"
          "the shorts. 'Q5 net vs all': a long-only investor holding Q5, after costs,\n"
          "against the equal-weighted average. Returns and costs in % a month.\n")
    pct = lambda v: f"{v * 100:+.2f}"
    print(t.to_string(formatters={"Q5 turnover": "{:.0%}".format, "Q1 turnover": "{:.0%}".format,
                                  "Q5-Q1": pct, "trading": lambda v: f"{v * 100:.2f}", "net": pct,
                                  "net NW t": "{:+.1f}".format, "net Sharpe": "{:+.2f}".format,
                                  "Q5 net vs all": pct}))
    if COST_NOTES:
        print(f"\nWhat to notice:\n{COST_NOTES}")
    return t


# ===========================================================================
# 8.3 - HOW LONG DOES A SIGNAL LAST?
# ===========================================================================
def full_panel() -> pd.DataFrame:
    """Every company-month from 2019, eligible or not: an old signal, or a
    return months ahead, may fall in a month the stock was not eligible."""
    p = pd.read_parquet(PANEL, columns=["symbol", "month", "ret_next", *NAMES[:-2]])
    d = pd.read_parquet(DAILY, columns=["symbol", "month", "volatility_12m", "max_day_1m"])
    return p.merge(d, on=["symbol", "month"], how="left")


def old_signals(e: pd.DataFrame, full: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 8 - DECAY: AN OLD SIGNAL AGAINST NEXT MONTH'S RETURN")
    rows = {}
    for k in LAGS:
        # Swap each stock's factors for its values k months earlier: same
        # months, same stocks, same next-month returns.
        old = full[["symbol", "month", *NAMES]].assign(month=full["month"] + k)
        e_k = e.drop(columns=NAMES).merge(old, on=["symbol", "month"], how="left")
        rows[f"{k}m old"] = monthly_ic(e_k, neutral=True).mean()
    t = pd.DataFrame(rows)
    fresh = t["0m old"]
    # Share of the fresh IC an old signal keeps; only for factors with a
    # real fresh IC.
    real = fresh.abs() >= 0.02
    t["6m kept"] = (t["6m old"] / fresh).where(real)
    t["12m kept"] = (t["12m old"] / fresh).where(real)
    t = t.loc[fresh.sort_values(ascending=False).index]
    print("Within-sector IC with NEXT month's return, using each factor's value from\n"
          "0, 1, 3, 6 or 12 months EARLIER. 'kept' = the old signal's IC as a share\n"
          "of the fresh one: high = a slow signal - rebalancing less often costs\n"
          "little.\n")
    kept = lambda v: "" if pd.isna(v) else f"{v:.0%}"
    print(t.to_string(formatters={**{f"{k}m old": "{:+.3f}".format for k in LAGS},
                                  "6m kept": kept, "12m kept": kept}))
    if DECAY_NOTES:
        print(f"\nWhat to notice:\n{DECAY_NOTES}")
    return t


def ahead(full: pd.DataFrame, h: int) -> pd.Series:
    """Return over the next h months, compounded, per (month, symbol). A
    company that delists inside the window keeps its delisting return and
    is cash (0%) after it. Windows running past the data are left out."""
    r = full.pivot(index="month", columns="symbol", values="ret_next")
    total = np.log1p(r.fillna(0))[::-1].rolling(h).sum()[::-1]     # months t .. t+h-1
    out = np.expm1(total).where(r.notna())
    last = r.index[r.notna().any(axis=1)].max()
    return out[out.index <= last - (h - 1)].stack()


def horizons(e: pd.DataFrame, full: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 9 - LONGER HORIZONS: 1 TO 12 MONTHS AHEAD - WHERE NEWEY-WEST MATTERS")
    rows, months, autocorr = {}, {}, {}
    for h in HORIZONS:
        future = ahead(full, h).rename("ret_next")
        e_h = e.drop(columns="ret_next").merge(future, left_on=["month", "symbol"], right_index=True)
        ic = monthly_ic(e_h, neutral=True)
        lags = max(3, h)                     # neighbouring windows share h-1 months
        months[h] = len(ic)
        autocorr[h] = ic.apply(lambda x: x.autocorr(1)).mean()
        for f in NAMES:
            x = ic[f].dropna()
            rows[(f, f"{h}m IC")] = x.mean()
            rows[(f, f"{h}m plain t")] = x.mean() / (x.std(ddof=0) / np.sqrt(len(x)))
            rows[(f, f"{h}m NW t")] = x.mean() / newey_west_se(x, lags)
    t = pd.Series(rows).unstack()[[f"{h}m {c}" for h in HORIZONS for c in ("IC", "plain t", "NW t")]]
    t = t.loc[t["1m IC"].sort_values(ascending=False).index]
    print("Within-sector IC with the return over the next h months. For h > 1 the\n"
          "windows of neighbouring months OVERLAP (they share h-1 months), so their\n"
          "ICs move together. NW t uses max(3, h) lags.\n"
          "Months measured: " + ", ".join(f"{h}m: {months[h]}" for h in HORIZONS) + "\n")
    print(t.to_string(formatters={c: "{:+.3f}".format if c.endswith("IC") else "{:+.1f}".format
                                  for c in t.columns}))
    print("\nIC autocorrelation, averaged over the factors: "
          + ", ".join(f"{h}m {autocorr[h]:+.2f}" for h in HORIZONS))
    if HORIZON_NOTES:
        print(f"\nWhat to notice:\n{HORIZON_NOTES}")
    return t


def report_card(neutral: pd.DataFrame, nw: pd.DataFrame, stable: pd.DataFrame,
                fifth: pd.DataFrame, cost: pd.DataFrame, decay: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 10 - PHASE 1 VS PHASE 2: THE REPORT CARD")
    t = pd.DataFrame({
        "P1 IC": PHASE1["P1 neutral"],
        "P2 IC": neutral.mean(),
        "NW t": nw.filter(like="lag 3").iloc[:, 0],
        "2023+": stable["2023+"],
        "no micro": stable["no micro"],
        "median LS": fifth["median Q5-Q1"],
        "net LS": cost["net"],
        "turnover": cost[["Q5 turnover", "Q1 turnover"]].mean(axis=1),
        "6m kept": decay["6m kept"],
    }).reindex(NAMES).sort_values("P2 IC", ascending=False)
    print("P1 IC: Phase 1 within-sector IC (yearly Kaggle data, 2014-2018). P2 IC:\n"
          "this study (monthly, 2021-2026). LS = Q5-Q1 and turnover in % a month;\n"
          "blank = not measurable (no Phase 1 data, or ties: no real fifths).\n")
    blank = lambda fmt: (lambda v: "" if pd.isna(v) else fmt.format(v))
    print(t.to_string(formatters={"P1 IC": blank("{:+.3f}"), "P2 IC": blank("{:+.3f}"),
                                  "NW t": blank("{:+.1f}"), "2023+": blank("{:+.3f}"),
                                  "no micro": blank("{:+.3f}"),
                                  "median LS": lambda v: "" if pd.isna(v) else f"{v * 100:+.2f}",
                                  "net LS": lambda v: "" if pd.isna(v) else f"{v * 100:+.2f}",
                                  "turnover": blank("{:.0%}"), "6m kept": blank("{:.0%}")}))
    if CARD_NOTES:
        print(f"\nWhat to notice:\n{CARD_NOTES}")
    return t


def main() -> None:
    e = load()
    coverage(e)
    raw = monthly_ic(e, neutral=False)
    neutral = monthly_ic(e, neutral=True)
    raw_vs_neutral(raw, neutral)
    nw = honest_t(neutral)
    stable = stability(e, neutral)
    q = fifths(e)
    even = even_factors(q)
    q = q[even]
    r = fifth_returns(e, q)
    fifth = fifth_table(e, q, r, [f for f in NAMES if f not in even])
    legs(e, r)
    cost = costs(e, q, r)
    full = full_panel()
    decay = old_signals(e, full)
    horizons(e, full)
    report_card(neutral, nw, stable, fifth, cost, decay)
    OUT.mkdir(parents=True, exist_ok=True)
    pd.concat({"raw": raw, "neutral": neutral}, axis=1).to_parquet(OUT / "ic_monthly.parquet")
    pd.concat(r, axis=1).to_parquet(OUT / "fifth_returns.parquet")


if __name__ == "__main__":
    main()
