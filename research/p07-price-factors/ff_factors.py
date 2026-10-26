"""
ff_factors.py  (P7.1 - rebuild French's factors from OUR data, and compare)
==========================================================================
Ken French publishes monthly factor returns built from CRSP and Compustat,
the academic gold standard (delisted companies included). If our panel (P6)
is right, the same recipe applied to OUR data should give nearly the same
numbers, month by month. A low match points at a problem in our data.

    python ff_factors.py

    STEP 1  The market: value-weighted return of all our stocks vs French's
    STEP 2  Size: small minus big (SMB), NYSE breakpoints, vs French's
    STEP 3  Value, profitability, investment (HML, RMW, CMA) - built from our
            point-in-time financial statements, so this tests P6.3b

Period: 2021-01 to 2026-08 (our study period, ending at French's last
month), with 2023 onward shown separately (P6: 2021-22 still miss a few
dead companies).
"""

from __future__ import annotations

from pathlib import Path

import matplotlib

matplotlib.use("Agg")

import matplotlib.pyplot as plt
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
FRENCH = ROOT / "data" / "reference" / "french_monthly.parquet"
RISK_FREE = ROOT / "data" / "reference" / "risk_free.parquet"
PLOTS = HERE / "plots"
START, END = pd.Timestamp("2021-01-31"), pd.Timestamp("2026-08-31")
CLEAN_FROM = pd.Timestamp("2023-01-31")

# What to notice, written AFTER running.
MARKET_NOTES = (
    "  -> The first run matched French at only 0.167: one penny stock, CLIS,\n"
    "     carried a $210 TRILLION market cap and was 78% of our value-weighted\n"
    "     'market' in Oct 2021. P6 now rejects market caps that are too big to\n"
    "     be true (over $10B with < 0.2% of it traded in a month). Rank ICs had\n"
    "     barely noticed (they moved by <= 0.003); value weights blew it up.\n"
    "  -> After the fix: 0.999, a typical month within 0.2 points of French.\n"
    "     Our market earns ~0.05 point a month less - different universes and\n"
    "     delisting returns (CRSP records the real ones; we assume -30%/0%).\n"
    "  -> Equal weights match far worse (0.80): 4,000 small stocks move\n"
    "     differently from a market dominated by a few giants.\n"
    "  -> Our T-bill rate is French's to within 0.02 points a month."
)
SIZE_NOTES = (
    "  -> SMB matches well: 0.964 for small-minus-big, 0.90 with French's 2x3\n"
    "     recipe - inside the 0.85-0.95 predicted, despite our NYSE flag being\n"
    "     TODAY's exchange. Our NYSE median, $3-4 billion, is the right size.\n"
    "  -> Why is the 2x3 version LOWER although it copies French? His SMB (5-\n"
    "     factor version) averages three 2x3 sorts - on book-to-market,\n"
    "     profitability AND investment - and is rebuilt once a year in June;\n"
    "     ours sorts on book-to-market only, every month. 7.3 adds the other\n"
    "     two sorts.\n"
    "  -> Small stocks LOST to big ones over these years (SMB -0.25%/month at\n"
    "     French, -0.24 to -0.29 ours) - the same 'bigger did better' as the\n"
    "     size factor's IC in 6.4."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def load() -> pd.DataFrame:
    """Our panel with LAST month's market cap and book-to-market attached.

    A portfolio formed at the end of month t-1 earns its return in month t,
    so weights and sorts must use t-1 values - never month t's own.
    """
    p = pd.read_parquet(PANEL, columns=["date", "symbol", "ret", "mcap", "nyse", "book_to_market"])
    prev = p[["date", "symbol", "mcap", "book_to_market", "nyse"]].copy()
    prev["date"] = prev["date"] + pd.offsets.MonthEnd(1)
    p = p[["date", "symbol", "ret"]].merge(prev.rename(columns={"mcap": "mcap_lag",
                                                                "book_to_market": "bm_lag",
                                                                "nyse": "nyse_lag"}),
                                           on=["date", "symbol"], how="inner")
    p = p[(p["date"] >= START) & (p["date"] <= END) & (p["mcap_lag"] > 0) & p["ret"].notna()]
    return p


def compare(ours: pd.Series, theirs: pd.Series, name: str) -> dict[str, float]:
    """Monthly match of two return series (percent): correlation, levels, gap."""
    both = pd.concat([ours.rename("ours"), theirs.rename("French")], axis=1, sort=True).dropna()
    gap = both["ours"] - both["French"]
    row = {"months": len(both), "corr": both["ours"].corr(both["French"]),
           "mean ours": both["ours"].mean(), "mean French": both["French"].mean(),
           "gap std": gap.std(), "worst gap": gap.abs().max()}
    late = both[both.index >= CLEAN_FROM]
    row["corr 2023+"] = late["ours"].corr(late["French"])
    return row


def show(rows: dict[str, dict]) -> None:
    print(pd.DataFrame(rows).T.to_string(formatters={
        "months": "{:.0f}".format, "corr": "{:.3f}".format, "corr 2023+": "{:.3f}".format,
        "mean ours": "{:+.2f}".format, "mean French": "{:+.2f}".format,
        "gap std": "{:.2f}".format, "worst gap": "{:.2f}".format}))
    print("\n  corr       - month-by-month correlation (1.000 = identical ups and downs)\n"
          "  mean       - average monthly return, % (ours vs French)\n"
          "  gap std    - how far apart a typical month is, percentage points\n"
          "  worst gap  - the largest single-month difference")


def value_weighted(p: pd.DataFrame, mask: pd.Series | None = None) -> pd.Series:
    """Monthly return of a portfolio weighted by last month's market cap, in %."""
    d = p if mask is None else p[mask]
    w = d["mcap_lag"]
    return (d["ret"] * w).groupby(d["date"]).sum() / w.groupby(d["date"]).sum() * 100


# ===========================================================================
# STEP 1 - THE MARKET
# ===========================================================================
def market(p: pd.DataFrame, french: pd.DataFrame, rf: pd.Series) -> pd.DataFrame:
    banner("STEP 1 - THE MARKET: VALUE-WEIGHTED RETURN OF ALL OUR STOCKS VS FRENCH'S")
    per_month = p.groupby("date").agg(stocks=("symbol", "size"), cap=("mcap_lag", "sum"))
    print(f"Stocks per month: {per_month['stocks'].min():,} to {per_month['stocks'].max():,}; "
          f"total market cap {per_month['cap'].iloc[0] / 1e12:.1f} trillion (start) -> "
          f"{per_month['cap'].iloc[-1] / 1e12:.1f} trillion (end)\n")

    vw = value_weighted(p)
    ew = p.groupby("date")["ret"].mean() * 100
    rf_pct = rf.reindex(vw.index) * 100
    rows = {
        "Mkt-RF (value-weighted)": compare(vw - rf_pct, french["Mkt-RF"], "Mkt-RF"),
        "Mkt-RF, equal-weighted": compare(ew - rf_pct, french["Mkt-RF"], "EW"),
        "RF: our T-bill vs French": compare(rf_pct, french["RF"], "RF"),
    }
    show(rows)
    if MARKET_NOTES:
        print(f"\nWhat to notice:\n{MARKET_NOTES}")
    return pd.DataFrame({"ours": vw - rf_pct, "French": french["Mkt-RF"]}).dropna()


# ===========================================================================
# STEP 2 - SIZE: SMALL MINUS BIG
# ===========================================================================
def size(p: pd.DataFrame, french: pd.DataFrame) -> pd.DataFrame:
    """SMB, French's way: split at the NYSE median market cap.

    Breakpoints come from NYSE stocks only, so that NASDAQ's many tiny
    companies do not drag the 'big' line down. CAUTION: our NYSE flag is the
    company's exchange TODAY (FMP has no history).

    Two versions:
      simple   - value-weighted small half minus big half
      2x3      - like French: also split by book-to-market (30% / 70% NYSE
                 points); SMB = mean of the 3 small portfolios minus mean
                 of the 3 big ones. French rebuilds his in June each year;
                 ours is rebuilt every month.
    """
    banner("STEP 2 - SIZE: SMALL MINUS BIG (SMB), NYSE BREAKPOINTS, VS FRENCH'S")
    nyse = p[p["nyse_lag"]]
    median = nyse.groupby("date")["mcap_lag"].median()
    p = p.assign(small=p["mcap_lag"] < p["date"].map(median))
    yearly = median.groupby(median.index.year).median() / 1e9
    print("NYSE median market cap (our breakpoint), $ billions, median month of each year:")
    print("  " + ", ".join(f"{y} {v:.1f}" for y, v in yearly.items()))
    share = p.groupby("date")["small"].mean().mean()
    print(f"  -> on average {share:.0%} of all our stocks fall below it (NASDAQ is mostly small)\n")

    simple = value_weighted(p, p["small"]) - value_weighted(p, ~p["small"])

    # 2x3 on book-to-market. Negative book value has no B/M: those stocks
    # are left out of the 2x3 sort, as in French's construction.
    bm = p.dropna(subset=["bm_lag"])
    cuts = bm[bm["nyse_lag"]].groupby("date")["bm_lag"].quantile([0.3, 0.7]).unstack()
    lo, hi = bm["date"].map(cuts[0.3]), bm["date"].map(cuts[0.7])
    bm = bm.assign(value=np.select([bm["bm_lag"] <= lo, bm["bm_lag"] >= hi], ["growth", "value"], "neutral"))
    port = {(s, v): value_weighted(bm, (bm["small"] == s) & (bm["value"] == v))
            for s in (True, False) for v in ("growth", "neutral", "value")}
    smb_2x3 = (sum(port[(True, v)] for v in ("growth", "neutral", "value"))
               - sum(port[(False, v)] for v in ("growth", "neutral", "value"))) / 3

    rows = {"SMB simple (small - big)": compare(simple, french["SMB"], "simple"),
            "SMB 2x3 (French's recipe)": compare(smb_2x3, french["SMB"], "2x3")}
    show(rows)
    if SIZE_NOTES:
        print(f"\nWhat to notice:\n{SIZE_NOTES}")
    return pd.DataFrame({"ours": smb_2x3, "French": french["SMB"]}).dropna()


# ===========================================================================
# STEP 3 - VALUE, PROFITABILITY, INVESTMENT (HML, RMW, CMA) - AND SMB AGAIN
# ===========================================================================
# French's 5-factor sort variables:
#   B/M  book equity / market cap          (positive book equity only)
#   OP   (gross profit - SG&A - R&D - interest) / book equity. Compustat's
#        SG&A INCLUDES R&D; FMP lists R&D separately. Leaving it out made
#        R&D-heavy firms look profitable: RMW matched at 0.74 instead of 0.90.
#   INV  growth of total assets
# High-minus-low in the theory's direction: HML = value - growth, RMW =
# robust - weak, CMA = conservative (LOW investment) - aggressive.
FIVE = {"HML": ("bm", +1), "RMW": ("op", +1), "CMA": ("inv", -1)}
STATEMENTS = ROOT / "data" / "p6" / "statements.parquet"


def operating_profitability(d: pd.DataFrame, be: pd.Series) -> pd.Series:
    costs = (d["sellingGeneralAndAdministrativeExpenses"].fillna(0)
             + d["researchAndDevelopmentExpenses"].fillna(0) + d["interestExpense"].fillna(0))
    return (d["grossProfit"] - costs) / be


def monthly_variables() -> pd.DataFrame:
    """Every month-end, from the latest point-in-time numbers (P6's TTM)."""
    cols = ["date", "symbol", "mcap", "nyse", "totalStockholdersEquity", "grossProfit",
            "sellingGeneralAndAdministrativeExpenses", "researchAndDevelopmentExpenses",
            "interestExpense", "asset_growth"]
    v = pd.read_parquet(PANEL, columns=cols)
    be = v["totalStockholdersEquity"].where(v["totalStockholdersEquity"] > 0)
    v["bm"] = be / v["mcap"].where(v["mcap"] > 0)
    v["op"] = operating_profitability(v, be)
    v["inv"] = v["asset_growth"]
    return v[["date", "symbol", "mcap", "nyse", "bm", "op", "inv"]]


def june_variables() -> pd.DataFrame:
    """French's timing, as closely as our data allows. Portfolios formed at
    the end of June of year y use the ANNUAL report for the fiscal year that
    ended in calendar y-1 (and filed by then), size = market cap at the end
    of June, B/M = that book equity over market cap at the end of December
    y-1, INV = total assets of fiscal y-1 over fiscal y-2."""
    s = pd.read_parquet(STATEMENTS)
    a = s[s["kind"] == "annual"].copy()
    a["fy"] = a["date"].dt.year
    panel = pd.read_parquet(PANEL, columns=["date", "symbol", "mcap", "nyse"])
    rows = []
    for y in range(2019, 2027):
        june = pd.Timestamp(year=y, month=6, day=30)
        now = a[(a["fy"] == y - 1) & (a["known_at"] < june)].sort_values("date").drop_duplicates("cik", keep="last")
        before = a[a["fy"] == y - 2].sort_values("date").drop_duplicates("cik", keep="last")
        d = now.merge(before[["cik", "totalAssets"]].rename(columns={"totalAssets": "ta_before"}),
                      on="cik", how="left")
        be = d["totalStockholdersEquity"].where(d["totalStockholdersEquity"] > 0)
        d["op"] = operating_profitability(d, be)
        d["inv"] = d["totalAssets"] / d["ta_before"].where(d["ta_before"] > 0) - 1
        d["be"] = be
        size = panel[panel["date"] == june][["symbol", "mcap", "nyse"]]
        dec = panel[panel["date"] == pd.Timestamp(year=y - 1, month=12, day=31)][["symbol", "mcap"]]
        d = size.merge(d[["cik", "be", "op", "inv"]], left_on="symbol", right_on="cik", how="left")
        d = d.merge(dec.rename(columns={"mcap": "me_dec"}), on="symbol", how="left")
        d["bm"] = d["be"] / d["me_dec"].where(d["me_dec"] > 0)
        d["date"] = june
        rows.append(d[["date", "symbol", "mcap", "nyse", "bm", "op", "inv"]])
    return pd.concat(rows, ignore_index=True)


def label_2x3(f: pd.DataFrame, var: str) -> pd.Series:
    """'S'/'B' + 'L'/'M'/'H' per stock and formation date, NYSE breakpoints:
    median market cap, and the 30th / 70th percentile of the variable."""
    d = f.dropna(subset=[var, "mcap"])
    ny = d[d["nyse"]].groupby("date")
    size_cut = d["date"].map(ny["mcap"].median())
    lo, hi = d["date"].map(ny[var].quantile(0.3)), d["date"].map(ny[var].quantile(0.7))
    size = np.where(d["mcap"] >= size_cut, "B", "S")
    group = np.select([d[var] <= lo, d[var] >= hi], ["L", "H"], "M")
    return pd.Series(np.char.add(size.astype(str), group.astype(str)), index=d.index)


def factor_returns(labels: pd.DataFrame, held: pd.DataFrame, sign: int) -> tuple[pd.Series, pd.Series]:
    """The H-minus-L factor and its SMB, from 6 value-weighted portfolios.

    `held` has one row per stock and HOLDING month t: its return and its
    weight (last month's market cap) - and the formation date its label
    comes from.
    """
    d = held.merge(labels, on=["form_date", "symbol"])
    w = d["mcap_lag"]
    ports = ((d["ret"] * w).groupby([d["date"], d["port"]]).sum()
             / w.groupby([d["date"], d["port"]]).sum()).unstack() * 100
    high = (ports["SH"] + ports["BH"]) / 2
    low = (ports["SL"] + ports["BL"]) / 2
    smb = ports[["SL", "SM", "SH"]].mean(axis=1) - ports[["BL", "BM", "BH"]].mean(axis=1)
    return sign * (high - low), smb


def five_factors(p: pd.DataFrame, french: pd.DataFrame) -> dict[str, pd.DataFrame]:
    banner("STEP 3 - VALUE, PROFITABILITY, INVESTMENT (HML, RMW, CMA) - AND SMB AGAIN")
    v = monthly_variables()
    held = p[["date", "symbol", "ret", "mcap_lag"]]

    # (a) French's timing: formed at the end of JUNE each year, held July to
    # June, on the previous fiscal year's annual report (june_variables).
    june = june_variables()
    held_a = held.assign(form_date=(held["date"] - pd.DateOffset(months=1)).map(
        lambda d: pd.Timestamp(year=d.year if d.month >= 6 else d.year - 1, month=6, day=30)))
    # (b) Re-formed every month on the latest numbers, held one month.
    held_b = held.assign(form_date=held["date"] - pd.offsets.MonthEnd(1))

    rows, out, smbs = {}, {}, {"annual": [], "monthly": []}
    for name, (var, sign) in FIVE.items():
        for label, form, h in (("annual", june, held_a), ("monthly", v, held_b)):
            labels = pd.DataFrame({"form_date": form["date"], "symbol": form["symbol"],
                                   "port": label_2x3(form, var)}).dropna()
            fac, smb = factor_returns(labels, h, sign)
            smbs[label].append(smb)
            rows[f"{name} ({label})"] = compare(fac, french[name], name)
            if label == "annual":
                out[name] = pd.DataFrame({"ours": fac, "French": french[name]}).dropna()
    for label in ("annual", "monthly"):
        smb = pd.concat(smbs[label], axis=1).mean(axis=1)    # French: mean of the 3 SMBs
        rows[f"SMB, 3 sorts ({label})"] = compare(smb, french["SMB"], "SMB")
    show(rows)
    if FIVE_NOTES:
        print(f"\nWhat to notice:\n{FIVE_NOTES}")
    return out


FIVE_NOTES = (
    "  -> Built French's way - June sorts on the previous fiscal year's annual\n"
    "     report - all four match at 0.93-0.99: HML 0.975, RMW 0.937, CMA 0.966,\n"
    "     SMB 0.985. So P6's statements AND their timing agree with Compustat.\n"
    "  -> Two definitions mattered more than any data error:\n"
    "     1. R&D. Compustat's SG&A includes it, FMP lists it apart. Without it,\n"
    "        RMW matched at only 0.74 (0.61 from 2023): R&D-heavy tech and\n"
    "        biotech looked profitable. 40% of companies report R&D.\n"
    "     2. Timing. With the latest quarter instead of last fiscal year, CMA\n"
    "        matched at 0.82; with the fiscal-year numbers, 0.97.\n"
    "  -> The MONTHLY versions (latest TTM, re-sorted every month) match less\n"
    "     (0.70-0.90) - by design, not by error: fresher numbers make a\n"
    "     different, faster signal. Which one predicts better is P8's question.\n"
    "  -> SMB as the mean of three sorts matches at 0.99 (one sort: 0.90) -\n"
    "     the guess from STEP 2 was right.\n"
    "  -> Our HML and RMW earn about what French's do (+0.73 vs +0.72, +0.32\n"
    "     vs +0.30 a month). Before P6's market-cap fix they earned ~0.13 more:\n"
    "     inflated 'big' penny stocks had sat in the value-weighted portfolios."
)


def plot(series: dict[str, pd.DataFrame], filename: str) -> None:
    PLOTS.mkdir(exist_ok=True)
    fig, axes = plt.subplots(1, len(series), figsize=(6 * len(series), 4), squeeze=False)
    for ax, (name, d) in zip(axes[0], series.items()):
        growth = (1 + d / 100).cumprod()
        ax.plot(growth.index, growth["French"], color="#2a78d6", lw=2, label="French (CRSP)")
        ax.plot(growth.index, growth["ours"], color="#eb6834", lw=2, label="ours (FMP, P6)")
        corr = d["ours"].corr(d["French"])
        ax.set_title(f"{name}: growth of $1, monthly corr {corr:.3f}", loc="left", fontsize=10)
        ax.legend(frameon=False, fontsize=8)
        ax.spines[["top", "right"]].set_visible(False)
    fig.tight_layout()
    path = PLOTS / filename
    fig.savefig(path, dpi=120)
    plt.close(fig)
    print(f"\nSaved chart -> {path}")


def main() -> None:
    french = pd.read_parquet(FRENCH)
    rf = pd.read_parquet(RISK_FREE)["rf"]
    p = load()
    mkt = market(p, french, rf)
    smb = size(p, french)
    plot({"Mkt-RF": mkt, "SMB": smb}, "ff_market_size.png")
    five = five_factors(p, french)
    plot(five, "ff_hml_rmw_cma.png")


if __name__ == "__main__":
    main()
