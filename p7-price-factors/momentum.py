"""
momentum.py  (P7 - the 12-1 momentum factor, built the way French builds Mom)
=============================================================================
Momentum: stocks that rose most over the past year tend to keep rising for a
few more months. To check our data and code, we build the factor EXACTLY the
way Ken French builds his Mom, then compare month by month (french_library.py).

    python momentum.py --demo     # synthetic panel: checks the CODE (works now)
    python momentum.py            # real panel from P6: checks the DATA (later)

    STEP 1  The input: one row per stock per month
    STEP 2  The signal: return from month t-12 to t-2, skipping t-1
    STEP 3  The sort: NYSE breakpoints, 2 size groups x 3 momentum groups
    STEP 4  Six value-weighted portfolios, held for month t
    STEP 5  Mom = winners minus losers; compare with French (or the truth)

French's recipe (from his Mom file):
    - At the end of month t-1, rank stocks by their return over t-12 .. t-2.
      Month t-1 is skipped: one-month returns REVERSE (that is ST_Rev), and
      would cancel part of the effect.
    - A stock needs a price at the end of t-13 and a return in t-2.
    - Breakpoints from NYSE stocks only: the median market cap splits Small /
      Big, the 30th and 70th prior-return percentiles split Low / Mid / High.
      All stocks (NYSE, AMEX, NASDAQ) are then sorted on those cutoffs.
    - Each of the six portfolios is value-weighted by market cap at the end
      of t-1, and earns its return in month t. Re-formed every month.
    - Mom = 1/2 (Small High + Big High) - 1/2 (Small Low + Big Low).

Input panel: P6's data/p6/monthly_panel.parquet
    date    month-end (every calendar month, no gaps per stock)
    symbol  the company's CIK (an id that survives ticker changes)
    ret     TOTAL return over the month, decimal (dividends included; in the
            month a stock dies, its delisting return)
    mcap    market cap at that month-end, dollars
    nyse    True if listed on the NYSE

How P6 answered the three open questions of the first draft:
    1. mcap history: each quarter's market cap (FMP enterprise-values),
       carried month by month with the price; implausible values rejected
       (P7.1 found a $210 TRILLION penny stock).
    2. NYSE history: not available - `nyse` is TODAY's exchange, an
       approximation. P7.1 showed NYSE breakpoints still work: SMB matched
       French at 0.90-0.97.
    3. Delisting returns: assumed, -30% for forced delistings (down 50%+ in
       6 months or under $1), 0% for acquisitions. CRSP records real ones.

STEP 6 adds the SHORT-TERM REVERSAL factor (French's ST_Rev): the same
2 x 3 sort, on last month's return alone, LOSERS minus winners.
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent
PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"   # to be built in P6
FRENCH = ROOT / "data" / "reference" / "french_monthly.parquet"

START = "2021-01"   # first holding month of the study (P6: FMP lacks earlier dead companies)
CLEAN_FROM = "2023-01"   # 2021-22 still miss a few dead companies (P6.4)

# The signal window, counted back from the holding month t.
FIRST_LAG = 12      # t-12: the oldest month in the window
SKIP = 1            # t-1: skipped
WINDOW = FIRST_LAG - SKIP   # 11 monthly returns, t-12 .. t-2

SIZE_CUT = 0.5               # NYSE median market cap
MOM_CUTS = (0.3, 0.7)        # NYSE 30th / 70th prior-return percentiles
PORTFOLIOS = ["SL", "SM", "SH", "BL", "BM", "BH"]   # Size x momentum (Low/Mid/High)

# The synthetic panel for --demo (STEP 1). Every stock has a slowly drifting
# expected return - so past winners really do keep winning - plus a one-month
# reversal, so that skipping month t-1 should help.
DEMO = dict(stocks=2_000, first="2002-01-31", last="2026-08-31", seed=7,
            drift_persistence=0.97, drift_sd=0.0012, noise_sd=0.10,
            reversal=0.10, market_mean=0.007, market_sd=0.045)

# What to notice in each step, written AFTER running. The DEMO notes describe
# the synthetic run; the real-data notes stay empty until P6 delivers.
NOTES = {
    "demo": {
        "panel": (
            "  -> About 1,350 stocks alive in any month, with listings born and dying\n"
            "     along the way - so the data rules in STEP 2 have work to do.\n"
            "  -> NYSE: about a third of the stocks but most of the value, as in the\n"
            "     real market (big companies list there)."
        ),
        "signal": (
            "  -> The two tests that matter both pass: the code agrees with price\n"
            "     ratios done by hand (t-2 over t-13), and scrambling every return\n"
            "     from the formation month on changes NOTHING - no look-ahead.\n"
            "  -> Past return is a weak, noisy guide to the true expected return\n"
            "     (rank correlation 0.14): a year of 10%-a-month noise hides a drift\n"
            "     of 0.5%. Real momentum is weak in the same way."
        ),
        "sort": (
            "  -> Small stocks are most of the COUNT but almost none of the VALUE:\n"
            "     the three Small portfolios together hold about 7% of market cap.\n"
            "  -> The NYSE median makes only ~28% of all stocks 'Big'; an all-stock\n"
            "     median would make it 50% and push many small NASDAQ names into\n"
            "     the Big half. That is why French uses NYSE breakpoints.\n"
            "  -> Fewer stocks in BL than BH: the losers have shrunk, so fewer of\n"
            "     them are still above the NYSE median."
        ),
        "portfolios": (
            "  -> High beats Low in both size groups (1.37 vs 1.12 small, 1.36 vs\n"
            "     1.15 big): the planted effect shows up. The gap is small next to a\n"
            "     ~5% monthly std - one portfolio's month says almost nothing."
        ),
        "factor": (
            "  -> Mom +0.23% a month, t = 2.4: the code finds the planted effect.\n"
            "     Sorting on the TRUE drift would earn +1.15%: a noisy signal keeps\n"
            "     only a fifth of what perfect knowledge would give.\n"
            "  -> NOT skipping t-1 turns it negative (-0.45%, t = -5.0): last month's\n"
            "     surprise partly reverses (planted at 10%), and that one month\n"
            "     swamps the eleven-month drift. This is the reason for the '-1' in\n"
            "     12-1. In real data the 12-0 version is weaker, not usually negative.\n"
            "  -> Next: the same code on P6's real panel, compared with French's Mom."
        ),
        "reversal": "",
    },
    "real": {
        "panel": (
            "  -> ~4,600 companies a month (P6's panel, 2019-2026: the first two years\n"
            "     feed the look-back). NYSE: a third of the stocks, half the value."
        ),
        "signal": (
            "  -> The hand check and the look-ahead test pass on REAL data too.\n"
            "  -> The hand check first landed on a company with CIK '0000000000' - a\n"
            "     placeholder. ~300 listings shared it and P6 had MERGED them into one\n"
            "     'company', silently dropping the rest. P6 now gives such listings\n"
            "     their own id (and maps bankrupt Q-tickers like EBIXQ back to EBIX)."
        ),
        "sort": (
            "  -> Same shape as French's: the three Small portfolios hold ~4% of the\n"
            "     value; with an all-stock median half the stocks would be 'Big'."
        ),
        "portfolios": (
            "  -> Small past LOSERS (SL) earned least, +0.35% a month vs ~1% for the\n"
            "     rest - the momentum effect lives mostly in small losers."
        ),
        "factor": (
            "  -> Our Mom tracks French's at 0.986 (0.991 from 2023), slope 0.97: the\n"
            "     prices, delisting returns and the 2 x 3 recipe all work. (Predicted\n"
            "     0.85-0.95.) Ours earns ~0.1 point a month more - a smaller universe\n"
            "     and assumed delisting returns for the losers.\n"
            "  -> But momentum did not PAY in these years: +0.25%/month at French, t\n"
            "     0.5. Its worst month, Jan 2023 (-16%), is a classic momentum crash:\n"
            "     2022's losers rebounded hard when the market turned.\n"
            "  -> Not skipping t-1 does slightly BETTER here (+0.55%) - because the\n"
            "     one-month reversal was itself negative in this period (STEP 6)."
        ),
        "reversal": (
            "  -> ST_Rev matches at 0.977 (0.986 from 2023).\n"
            "  -> It LOST money: -0.45%/month at French, -0.50% ours. Last month's\n"
            "     losers kept losing instead of bouncing back. The classic reversal\n"
            "     effect (Jegadeesh 1990) has been weak for years, especially among\n"
            "     big, liquid stocks - value weights make this a big-stock factor."
        ),
    },
}


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def notice(mode: str, step: str) -> None:
    if NOTES[mode][step]:
        print(f"\nWhat to notice:\n{NOTES[mode][step]}")


# ===========================================================================
# STEP 1 - THE INPUT PANEL
# ===========================================================================
def demo_panel(p: dict = DEMO) -> pd.DataFrame:
    """A fake market where the true momentum effect is known."""
    rng = np.random.default_rng(p["seed"])
    dates = pd.date_range(p["first"], p["last"], freq="ME")
    T, N = len(dates), p["stocks"]

    # Expected return: AR(1) around zero. Its stationary spread across stocks
    # is drift_sd / sqrt(1 - persistence^2), about 0.5% a month.
    drift = np.zeros((T, N))
    drift[0] = rng.normal(0, p["drift_sd"] / np.sqrt(1 - p["drift_persistence"] ** 2), N)
    for t in range(1, T):
        drift[t] = p["drift_persistence"] * drift[t - 1] + rng.normal(0, p["drift_sd"], N)

    noise = rng.normal(0, p["noise_sd"], (T, N))
    market = rng.normal(p["market_mean"], p["market_sd"], (T, 1))
    ret = market + drift + noise
    ret[1:] -= p["reversal"] * noise[:-1]          # last month's surprise partly reverses
    ret = np.clip(ret, -0.95, None)

    # Size: random start, then it grows with the stock's returns. Bigger
    # stocks are more likely to be on the NYSE (as in the real market).
    log_size = rng.normal(20, 1.8, N)              # e^20 ~ $500M
    mcap = np.exp(log_size) * np.cumprod(1 + ret, axis=0)
    nyse = rng.random(N) < 1 / (1 + np.exp(-(log_size - 21)))

    # Listings come and go: a third of the stocks live only part of the time.
    born = np.where(rng.random(N) < 0.33, rng.integers(0, T, N), 0)
    dies = np.where(rng.random(N) < 0.33, rng.integers(0, T, N) + 1, T)
    alive = (np.arange(T)[:, None] >= born) & (np.arange(T)[:, None] < np.maximum(dies, born + 1))

    df = pd.DataFrame({
        "date": np.repeat(dates, N),
        "symbol": np.tile([f"S{i:04d}" for i in range(N)], T),
        "ret": ret.ravel(), "mcap": mcap.ravel(),
        "nyse": np.tile(nyse, T), "drift": drift.ravel(),
    })
    return df[alive.ravel()].reset_index(drop=True)


def load_panel(mode: str) -> pd.DataFrame:
    banner("STEP 1 - THE INPUT: ONE ROW PER STOCK PER MONTH")
    if mode == "demo":
        panel = demo_panel()
        print("  SYNTHETIC panel: a known momentum effect is planted, so we can see")
        print("  whether the code finds it. Nothing here says anything about real stocks.")
    else:
        if not PANEL.exists():
            raise SystemExit(f"  {PANEL} does not exist yet - P6 builds it. "
                             "Run `python momentum.py --demo` to test the code.")
        panel = pd.read_parquet(PANEL)
        missing = {"date", "symbol", "ret", "mcap", "nyse"} - set(panel.columns)
        if missing:
            raise SystemExit(f"  Panel is missing columns: {sorted(missing)}")

    per_month = panel.groupby("date")["symbol"].nunique()
    print(f"\n  {len(panel):,} stock-months, {panel['symbol'].nunique():,} stocks, "
          f"{panel['date'].min():%Y-%m} .. {panel['date'].max():%Y-%m}")
    print(f"  Stocks per month: min {per_month.min():,}, median {per_month.median():,.0f}, "
          f"max {per_month.max():,}")
    print(f"  On the NYSE: {panel['nyse'].mean():.0%} of stock-months, "
          f"{panel.loc[panel['nyse'], 'mcap'].sum() / panel['mcap'].sum():.0%} of market cap")
    notice(mode, "panel")
    return panel


# ===========================================================================
# STEP 2 - THE SIGNAL
# ===========================================================================
def wide(panel: pd.DataFrame, column: str) -> pd.DataFrame:
    """date x symbol, on a FULL monthly calendar - so shift(k) means k months."""
    w = panel.pivot(index="date", columns="symbol", values=column)
    return w.reindex(pd.date_range(w.index.min(), w.index.max(), freq="ME"))


def prior_return(ret: pd.DataFrame, first_lag: int = FIRST_LAG, skip: int = SKIP) -> pd.DataFrame:
    """Cumulative return over months t-first_lag .. t-(skip+1), indexed by the
    FORMATION month-end f = t-1. In rows: f-(first_lag-1) .. f-skip.
    With 12 and 1: months t-12 .. t-2; with 12 and 0: t-12 .. t-1.
    """
    window = first_lag - skip
    log_ret = np.log1p(ret)
    # A gap inside the window counts as 0% (French allows missing months
    # between t-12 and t-3 when the price is missing).
    cum = np.expm1(log_ret.fillna(0).shift(skip).rolling(window).sum())
    # French's data rules: a price at the end of t-13 (= a return in t-12)
    # and a return in the newest month of the window (t-2).
    oldest = ret.shift(first_lag - 1).notna()
    newest = ret.shift(skip).notna()
    return cum.where(oldest & newest)


def signal_checks(ret: pd.DataFrame, signal: pd.DataFrame, panel: pd.DataFrame) -> None:
    """Two tests that would catch the classic timing bugs."""
    # (a) By hand for one stock: price at t-2 over price at t-13, minus 1.
    sym = signal.notna().sum().idxmax()
    price = (1 + ret[sym].fillna(0)).cumprod()
    f = signal[sym].dropna().index[len(signal[sym].dropna()) // 2]   # a formation month
    i = price.index.get_loc(f)
    by_hand = price.iloc[i - SKIP] / price.iloc[i - SKIP - WINDOW] - 1
    print(f"  Hand check, {sym} formed {f:%Y-%m}: price {price.index[i - SKIP]:%Y-%m} / "
          f"price {price.index[i - SKIP - WINDOW]:%Y-%m} - 1 = {by_hand:+.4f}; "
          f"code says {signal.loc[f, sym]:+.4f}")

    # (b) Look-ahead: scramble every return from month f onward. A signal
    # formed at f must not change - it may only use months up to f-1.
    scrambled = ret.copy()
    scrambled.loc[f:] = scrambled.loc[f:].sample(frac=1, axis=1, random_state=0).values
    changed = (prior_return(scrambled).loc[f] - signal.loc[f]).abs().max()
    print(f"  Look-ahead test: scramble all returns from {f:%Y-%m} on; signals formed "
          f"{f:%Y-%m} change by at most {changed:.1e} (must be 0)")

    if "drift" in panel:
        drift = wide(panel, "drift")
        ic = signal.rank(axis=1).corrwith(drift.rank(axis=1), axis=1).dropna()
        print(f"  Demo only - rank correlation of the signal with the TRUE expected "
              f"return: mean {ic.mean():.2f} (1 would be a perfect signal)")


def make_signal(panel: pd.DataFrame, mode: str) -> tuple[pd.DataFrame, pd.DataFrame]:
    banner("STEP 2 - THE SIGNAL: RETURN FROM t-12 TO t-2, SKIPPING t-1")
    ret = wide(panel, "ret")
    signal = prior_return(ret)
    has = signal.notna().sum(axis=1)
    alive = ret.notna().sum(axis=1)
    print(f"  Formation months with a signal: {(has > 0).sum()} of {len(signal)} "
          f"(the first {FIRST_LAG - 1} cannot have one)")
    print(f"  Stocks alive vs with a signal, median month: {alive.median():,.0f} vs "
          f"{has[has > 0].median():,.0f} - the rest are under a year old\n")
    signal_checks(ret, signal, panel)
    notice(mode, "signal")
    return ret, signal


# ===========================================================================
# STEP 3 - THE SORT
# ===========================================================================
def sort_2x3(signal: pd.DataFrame, panel: pd.DataFrame) -> pd.DataFrame:
    """One row per stock per formation month: its signal, size, NYSE flag
    and portfolio label (e.g. 'BH' = Big, High prior return)."""
    mcap, nyse = wide(panel, "mcap"), wide(panel, "nyse")
    df = pd.DataFrame({"signal": signal.stack().dropna(), "mcap": mcap.stack().dropna(),
                       "nyse": nyse.stack().dropna()}).dropna()
    df.index.names = ["date", "symbol"]
    df["nyse"] = df["nyse"].astype(bool)

    # Breakpoints from NYSE stocks only, month by month.
    ny = df[df["nyse"]].groupby(level="date")
    cuts = pd.DataFrame({"size": ny["mcap"].quantile(SIZE_CUT),
                         "low": ny["signal"].quantile(MOM_CUTS[0]),
                         "high": ny["signal"].quantile(MOM_CUTS[1])})
    df = df.join(cuts, on="date")
    size = np.where(df["mcap"] >= df["size"], "B", "S")
    mom = np.select([df["signal"] <= df["low"], df["signal"] >= df["high"]], ["L", "H"], "M")
    df["port"] = np.char.add(size.astype(str), mom.astype(str))
    return df.drop(columns=["size", "low", "high"])


def show_sort(sorted_: pd.DataFrame, mode: str) -> None:
    banner("STEP 3 - THE SORT: NYSE BREAKPOINTS, 2 SIZE x 3 MOMENTUM GROUPS")
    counts = sorted_.groupby(["date", "port"]).size().unstack()[PORTFOLIOS]
    share = sorted_.groupby(["date", "port"])["mcap"].sum().unstack()[PORTFOLIOS]
    share = share.div(share.sum(axis=1), axis=0)
    print("  Median per month:     " + "  ".join(f"{p:>6}" for p in PORTFOLIOS))
    print("    stocks              " + "  ".join(f"{v:>6,.0f}" for v in counts.median()))
    print("    share of market cap " + "  ".join(f"{v:>6.0%}" for v in share.median()))

    # What NYSE breakpoints change: cut on ALL stocks and see who is 'Big'.
    by_all = sorted_.groupby(level="date")["mcap"].transform("median")
    big_nyse = (sorted_["port"].str[0] == "B").mean()
    big_all = (sorted_["mcap"] >= by_all).mean()
    print(f"\n  Stocks counted as Big: {big_nyse:.0%} with the NYSE median, "
          f"{big_all:.0%} with the all-stock median")
    notice(mode, "sort")


# ===========================================================================
# STEP 4 - SIX PORTFOLIOS
# ===========================================================================
def portfolio_returns(sorted_: pd.DataFrame, ret: pd.DataFrame) -> pd.DataFrame:
    """Value-weighted return of each portfolio in month t (formed at t-1).
    Indexed by the HOLDING month t, like French."""
    nxt = ret.shift(-1).stack().dropna()   # row f holds the return of month f+1
    nxt.index.names = ["date", "symbol"]
    df = sorted_.join(nxt.rename("next_ret"), how="inner")
    # A stock with no return in month t drops out of that month. With real
    # data, P6 must supply the delisting return instead (open question 3).
    df["w_ret"] = df["mcap"] * df["next_ret"]
    g = df.groupby(["date", "port"])
    vw = (g["w_ret"].sum() / g["mcap"].sum()).unstack()[PORTFOLIOS]
    vw.index = vw.index + pd.offsets.MonthEnd(1)   # formation f -> holding month f+1
    return vw.loc[START:]


def show_portfolios(ports: pd.DataFrame, mode: str) -> None:
    banner("STEP 4 - SIX VALUE-WEIGHTED PORTFOLIOS, HELD FOR ONE MONTH")
    print(f"  Holding months {ports.index.min():%Y-%m} .. {ports.index.max():%Y-%m} "
          f"({len(ports)})\n")
    print(f"  {'':<14}" + "".join(f"{p:>8}" for p in PORTFOLIOS))
    print(f"  {'mean % / mo':<14}" + "".join(f"{v:>8.2f}" for v in ports.mean() * 100))
    print(f"  {'std % / mo':<14}" + "".join(f"{v:>8.2f}" for v in ports.std() * 100))
    notice(mode, "portfolios")


# ===========================================================================
# STEP 5 - THE FACTOR
# ===========================================================================
def mom_factor(ports: pd.DataFrame) -> pd.Series:
    return ((ports["SH"] + ports["BH"]) / 2 - (ports["SL"] + ports["BL"]) / 2).rename("Mom")


def summary(name: str, s: pd.Series) -> str:
    t = s.mean() / (s.std() / np.sqrt(len(s)))
    return (f"  {name:<26} mean {s.mean():+6.2f}%  std {s.std():5.2f}%  t {t:+5.2f}  "
            f"worst {s.min():+6.2f}% ({s.idxmin():%Y-%m})")


def compare(mom: pd.Series, mode: str, sorted_: pd.DataFrame, ret: pd.DataFrame,
            panel: pd.DataFrame) -> None:
    banner("STEP 5 - MOM = WINNERS MINUS LOSERS")
    ours = mom * 100
    print(summary("ours (12-1)", ours))

    # The same factor WITHOUT skipping month t-1 (a 12-0 signal).
    no_skip = prior_return(ret, FIRST_LAG, 0)
    ours_12_0 = mom_factor(portfolio_returns(sort_2x3(no_skip, panel), ret)) * 100
    print(summary("same, no skip (t-12..t-1)", ours_12_0))

    if mode == "demo":
        # The truth: sort on the TRUE expected return instead of past returns.
        truth = mom_factor(portfolio_returns(sort_2x3(wide(panel, "drift"), panel), ret)) * 100
        print(summary("sorted on the TRUE drift", truth))
        print(f"\n  Correlation, ours vs truth-sorted: {ours.corr(truth):.2f}")
    else:
        french = pd.read_parquet(FRENCH)["Mom"]
        both = pd.concat([ours, french], axis=1, keys=["ours", "french"], sort=True).dropna()
        diff = both["ours"] - both["french"]
        slope = np.polyfit(both["french"], both["ours"], 1)[0]
        print(summary("French Mom", both["french"]))
        print(f"\n  vs French, {both.index[0]:%Y-%m} .. {both.index[-1]:%Y-%m} ({len(both)} months):")
        late = both.loc[CLEAN_FROM:]
        print(f"    correlation {both.corr().iloc[0, 1]:.3f} (2023+: {late.corr().iloc[0, 1]:.3f})   "
              f"slope {slope:.2f}   tracking error {diff.std():.2f}% / mo   "
              f"mean diff {diff.mean():+.2f}%")
        print("\n  Largest gaps:")
        top = both.assign(diff=diff).reindex(diff.abs().sort_values(ascending=False).index)
        print(top.head(6).to_string(float_format=lambda v: f"{v:+7.2f}"))
    notice(mode, "factor")


# ===========================================================================
# STEP 6 - SHORT-TERM REVERSAL
# ===========================================================================
def st_reversal(ret: pd.DataFrame, panel: pd.DataFrame, mode: str) -> None:
    """French's ST_Rev: sort on the PRIOR MONTH's return alone (t-1), the
    same 2 x 3 NYSE sort, then LOSERS minus winners:
        ST_Rev = 1/2 (SL + BL) - 1/2 (SH + BH)
    It bets that last month's biggest moves partly reverse - the effect the
    12-1 momentum signal skips month t-1 to avoid.
    """
    banner("STEP 6 - SHORT-TERM REVERSAL: LAST MONTH'S LOSERS MINUS ITS WINNERS")
    last_month = prior_return(ret, first_lag=1, skip=0)
    ports = portfolio_returns(sort_2x3(last_month, panel), ret)
    rev = ((ports["SL"] + ports["BL"]) / 2 - (ports["SH"] + ports["BH"]) / 2) * 100
    print(summary("ours ST_Rev", rev))
    if mode == "real":
        french = pd.read_parquet(FRENCH)["ST_Rev"]
        both = pd.concat([rev, french], axis=1, keys=["ours", "french"], sort=True).dropna()
        late = both.loc[CLEAN_FROM:]
        print(summary("French ST_Rev", both["french"]))
        print(f"\n  vs French: correlation {both.corr().iloc[0, 1]:.3f} "
              f"(2023+: {late.corr().iloc[0, 1]:.3f}), tracking error "
              f"{(both['ours'] - both['french']).std():.2f}% / mo")
    notice(mode, "reversal")


def main() -> None:
    mode = "demo" if "--demo" in sys.argv[1:] else "real"
    panel = load_panel(mode)
    ret, signal = make_signal(panel, mode)
    sorted_ = sort_2x3(signal, panel)
    show_sort(sorted_, mode)
    ports = portfolio_returns(sorted_, ret)
    show_portfolios(ports, mode)
    compare(mom_factor(ports), mode, sorted_, ret, panel)
    st_reversal(ret, panel, mode)


if __name__ == "__main__":
    main()
