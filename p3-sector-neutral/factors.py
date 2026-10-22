"""
factors.py  (P3 - copied unchanged from P2: the factor zoo)
=================================
Every factor tested in P2, grouped into families, each with the rule that
turns it into a SCORE.

A factor is one number per stock per year, used to RANK stocks. Each one
comes with a DIRECTION fixed in advance from economic reasoning and the
academic literature - never from looking at our results:

    direction = +1   higher value = expected to do better
    direction = -1   lower value  = expected to do better

score = direction x value, so for EVERY factor "higher score = better".
All later analysis works on scores and never has to remember directions.

Each Factor also carries its own `compute` function, so adding a factor to
the zoo is one entry in a list - the analysis code never changes.
See FACTOR_CATALOG.md for the full story of each factor.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
from typing import Callable

import numpy as np
import pandas as pd
from stock_data import RETURN, YEAR, load_panel


@dataclass(frozen=True)
class Factor:
    name: str
    family: str
    direction: int  # +1 = higher is better, -1 = lower is better
    reason: str     # the economic logic, in one line
    source: str     # where the idea comes from
    compute: Callable[[pd.DataFrame], pd.Series]  # panel -> raw value per row


# ---------------------------------------------------------------------------
# Helpers used by the compute functions
# ---------------------------------------------------------------------------
def ratio(numerator: pd.Series, denominator: pd.Series) -> pd.Series:
    """numerator / denominator, but only where the denominator is POSITIVE.

    "Profit per dollar of market value" means nothing when the market value,
    enterprise value or book value is zero or negative, so those rows become
    missing instead of producing nonsense (or infinity).
    """
    return numerator / denominator.where(denominator > 0)


def positive_book_equity(panel: pd.DataFrame) -> pd.Series:
    """True where shareholders' equity is positive.

    Negative book equity makes "price / book" and "profit / equity" meaningless
    (a loss divided by a negative equity looks like a profit). Like Fama &
    French, we leave those companies out of the factors that divide by it.
    """
    return panel["Total shareholders equity"] > 0


@lru_cache(maxsize=1)
def all_rows() -> pd.DataFrame:
    """Every row of all five files, UNCLEANED - loaded once, then reused.

    Previous-year values are looked up here rather than in the cleaned panel,
    so a company dropped by the cleaning rule last year still has a "last year".
    """
    return load_panel(clean=False)


def previous_year(panel: pd.DataFrame,
                  compute: Callable[[pd.DataFrame], pd.Series],
                  years_back: int = 1) -> pd.Series:
    """The value of `compute` for the SAME company `years_back` years earlier.

    Take every row, add 1 to its year, and attach the value to the same
    company's row one year later:

        row (AAPL, 2016): value = x   ->   row (AAPL, 2017): previous = x

    Missing where the company has no row that many years before (always in
    the first `years_back` files).
    """
    rows = all_rows()
    shifted = pd.Series(compute(rows).to_numpy(),
                        index=pd.MultiIndex.from_arrays([rows["Ticker"], rows[YEAR] + years_back]))
    keys = pd.MultiIndex.from_frame(panel[["Ticker", YEAR]])
    return pd.Series(shifted.reindex(keys).to_numpy(), index=panel.index)


def past_year_return(panel: pd.DataFrame) -> pd.Series:
    """MOMENTUM: each stock's price change during the report year itself.

    The data never gives it directly, but the previous year's file does:
    the 2016 row's "next_year_return" IS the stock's price change during
    2017. So momentum is simply the previous year's next_year_return:

        row (AAPL, 2016): next_year_return = +48%  (price change in 2017)
        -> becomes row (AAPL, 2017): momentum = +48%

    No look-ahead: that 2017 price change was known by 31 Dec 2017, before
    the 2018 price change we are predicting from the 2017 row had begun.
    """
    return previous_year(panel, lambda p: p[RETURN])


def book_to_market(panel: pd.DataFrame) -> pd.Series:
    pb = panel["PB ratio"].where(positive_book_equity(panel) & (panel["PB ratio"] > 0))
    return 1 / pb


def flag(condition: pd.Series, *inputs: pd.Series) -> pd.Series:
    """1.0 if the condition holds, 0.0 if not, NaN if any input is missing.

    Needed because a comparison with a missing value is simply False in
    pandas - which would silently count "unknown" as "failed the test".
    """
    known = pd.concat(inputs, axis=1).notna().all(axis=1)
    return condition.astype(float).where(known)


def piotroski_signals(p: pd.DataFrame) -> pd.DataFrame:
    """Piotroski (2000): nine yes/no tests of financial health, 1 point each.

    Five of them compare THIS year with LAST year, using previous_year().
    """
    roa = lambda q: q["Net Income"] / q["Total assets"]
    cfo = lambda q: q["Operating Cash Flow"] / q["Total assets"]
    debt = lambda q: q["Long-term debt"] / q["Total assets"]
    liquidity = lambda q: q["currentRatio"]
    margin = lambda q: q["grossProfitMargin"]
    turnover = lambda q: q["assetTurnover"]

    now = {name: f(p) for name, f in [("roa", roa), ("cfo", cfo), ("debt", debt),
                                       ("liquidity", liquidity), ("margin", margin),
                                       ("turnover", turnover)]}
    before = {name: previous_year(p, f) for name, f in [("roa", roa), ("debt", debt),
                                                         ("liquidity", liquidity),
                                                         ("margin", margin),
                                                         ("turnover", turnover)]}
    shares = p["Weighted Average Shares Growth"]
    return pd.DataFrame({
        # profitability
        "1 profitable (ROA > 0)":        flag(now["roa"] > 0, now["roa"]),
        "2 cash positive (CFO > 0)":     flag(now["cfo"] > 0, now["cfo"]),
        "3 ROA improved":                flag(now["roa"] > before["roa"], now["roa"], before["roa"]),
        "4 cash beats profit (CFO>ROA)": flag(now["cfo"] > now["roa"], now["cfo"], now["roa"]),
        # leverage and liquidity
        "5 less long-term debt":         flag(now["debt"] < before["debt"], now["debt"], before["debt"]),
        "6 current ratio improved":      flag(now["liquidity"] > before["liquidity"],
                                              now["liquidity"], before["liquidity"]),
        "7 no new shares issued":        flag(shares <= 0, shares),
        # operating efficiency
        "8 gross margin improved":       flag(now["margin"] > before["margin"],
                                              now["margin"], before["margin"]),
        "9 asset turnover improved":     flag(now["turnover"] > before["turnover"],
                                              now["turnover"], before["turnover"]),
    }, index=p.index)


def piotroski_f_score(p: pd.DataFrame) -> pd.Series:
    """0-9 points; missing unless all nine tests can be scored (as in the paper)."""
    return piotroski_signals(p).sum(axis=1, min_count=9)


# ---------------------------------------------------------------------------
# 1. VALUE - how cheap is the stock, relative to what the company produces?
#    Every value factor is "something the company has or earns" divided by
#    "what the market charges for it", so higher = cheaper = better.
#    Cash-flow statement outflows are NEGATIVE in this data (dividends paid,
#    shares bought back), hence the minus signs in the two payout yields.
# ---------------------------------------------------------------------------
VALUE = [
    Factor("Earnings yield", "Value", +1,
           "more earnings per dollar of share price = cheaper",
           "Basu (1977)",
           lambda p: p["Earnings Yield"]),
    Factor("Book-to-market", "Value", +1,
           "more book value per dollar of share price = cheaper",
           "Fama & French (1992, 1993), HML",
           book_to_market),
    Factor("Sales-to-price", "Value", +1,
           "more sales per dollar of share price; works for loss-makers too",
           "Barbee, Mukherji & Raines (1996)",
           lambda p: ratio(p["Revenue"], p["Market Cap"])),
    Factor("Cash-flow-to-price", "Value", +1,
           "more operating cash flow per dollar of share price",
           "Lakonishok, Shleifer & Vishny (1994)",
           lambda p: ratio(p["Operating Cash Flow"], p["Market Cap"])),
    Factor("FCF yield", "Value", +1,
           "more free cash flow (after investment) per dollar of share price",
           "practitioner standard",
           lambda p: ratio(p["Free Cash Flow"], p["Market Cap"])),
    Factor("EBITDA-to-EV", "Value", +1,
           "operating profit per dollar of the WHOLE firm, debt included",
           "practitioner standard; Loughran & Wellman (2011)",
           lambda p: ratio(p["EBITDA"], p["Enterprise Value"])),
    Factor("Dividend yield", "Value", +1,
           "cash dividends per dollar of share price",
           "classic; weak on its own in most studies",
           lambda p: ratio(-p["Dividend payments"], p["Market Cap"])),
    Factor("Net payout yield", "Value", +1,
           "(dividends + buybacks - new shares issued) per dollar of share price",
           "Boudoukh, Michaely, Richardson & Roberts (2007)",
           lambda p: ratio(-(p["Dividend payments"] + p["Issuance (buybacks) of shares"]),
                           p["Market Cap"])),
]

# ---------------------------------------------------------------------------
# 2. QUALITY - is the company profitable, and are the profits real?
#    Three kinds: how MUCH it earns (returns, margins), how REAL the profit
#    is (cash vs accounting profit), and an all-round health check (F-score).
#    In this data "SG&A Expense" excludes R&D, and
#    Operating Income = Revenue - Cost of Revenue - SG&A - R&D (checked on AAPL).
# ---------------------------------------------------------------------------
QUALITY = [
    # The BENCHMARK for every profit-based factor: just "did it make a profit?"
    # Added after the Size & safety round showed that most of the profit signal
    # is profit-vs-loss. A profit factor is only interesting if it beats this.
    Factor("Profitable (yes/no)", "Quality", +1,
           "benchmark: 1 if net income > 0, else 0 - nothing more",
           "added by us as a baseline",
           lambda p: (p["Net Income"] > 0).astype(float).where(p["Net Income"].notna())),
    Factor("ROA", "Quality", +1,
           "profit per dollar of ALL assets - not flattered by borrowing",
           "classic; part of Piotroski (2000) and Fama-French profitability work",
           lambda p: ratio(p["Net Income"], p["Total assets"])),
    Factor("Return on capital", "Quality", +1,
           "operating profit per dollar of long-term capital (ROCE)",
           "practitioner standard (Greenblatt's 'Magic Formula' uses a version)",
           lambda p: ratio(p["Operating Income"],
                           p["Total assets"] - p["Total current liabilities"])),
    Factor("Operating profitability", "Quality", +1,
           "(operating income - interest) per dollar of book equity",
           "Fama & French (2015), the RMW factor's exact definition",
           lambda p: ratio(p["Operating Income"] - p["Interest Expense"],
                           p["Total shareholders equity"])),
    Factor("Accruals", "Quality", -1,
           "profit NOT backed by cash (net income - operating cash flow) / assets",
           "Sloan (1996); cash-flow version: Hribar & Collins (2002)",
           lambda p: ratio(p["Net Income"] - p["Operating Cash Flow"], p["Total assets"])),
    Factor("Income quality", "Quality", +1,
           "operating cash flow / net income; only defined when profit > 0",
           "practitioner ratio",
           lambda p: ratio(p["Operating Cash Flow"], p["Net Income"])),
    Factor("Piotroski F-score", "Quality", +1,
           "nine yes/no health checks, one point each (0-9)",
           "Piotroski (2000)",
           piotroski_f_score),
    Factor("Net margin", "Quality", +1,
           "more profit per dollar of sales = a stronger business",
           "quality investing",
           lambda p: p["netProfitMargin"]),
    Factor("FCF margin", "Quality", +1,
           "cash profit is harder to dress up than accounting profit",
           "quality investing",
           lambda p: p["Free Cash Flow margin"]),
    Factor("Payout ratio", "Quality", +1,
           "paying out cash signals confidence and discipline",
           "Asness, Frazzini & Pedersen (2019), Quality Minus Junk",
           lambda p: p["payoutRatio"]),
    Factor("ROE", "Quality", +1,
           "more profit per dollar of shareholders' money",
           "Fama & French (2015), RMW; Hou, Xue & Zhang (2015)",
           lambda p: p["ROE"].where(positive_book_equity(p))),
    Factor("Gross profitability", "Quality", +1,
           "gross profit / total assets - the cleanest profit measure",
           "Novy-Marx (2013)",
           lambda p: ratio(p["Gross Profit"], p["Total assets"])),
]

# ---------------------------------------------------------------------------
# 3. INVESTMENT & GROWTH - how fast is the company expanding?
#    The academic finding: companies that grow their assets, spending or
#    share count FAST tend to do WORSE afterwards (direction -1). Managers
#    expand when their shares are expensive and opportunities look rosy -
#    and the market over-extrapolates past growth.
#
#    Changes are scaled by TOTAL ASSETS, not expressed as growth rates:
#    a growth rate from a zero or negative base (no inventory last year, a
#    loss last year) is meaningless - the same "ratio trap" as income quality.
# ---------------------------------------------------------------------------
def change_over_assets(column: str) -> Callable[[pd.DataFrame], pd.Series]:
    """(this year's value - last year's value) / this year's total assets."""
    def compute(p: pd.DataFrame) -> pd.Series:
        change = p[column] - previous_year(p, lambda q: q[column])
        return ratio(change, p["Total assets"])
    return compute


def capex_growth(p: pd.DataFrame) -> pd.Series:
    """Growth in capital spending. Capex is an OUTFLOW (negative) in the data."""
    capex_now = -p["Capital Expenditure"]
    capex_before = previous_year(p, lambda q: -q["Capital Expenditure"])
    return ratio(capex_now - capex_before, capex_before)


INVESTMENT = [
    Factor("Asset growth", "Investment", -1,
           "companies that expand fast tend to overpay and disappoint",
           "Cooper, Gulen & Schill (2008); Fama & French (2015), CMA",
           lambda p: p["Asset Growth"]),
    Factor("Share issuance", "Investment", -1,
           "firms issue shares when they are expensive, buy back when cheap",
           "Pontiff & Woodgate (2008); Daniel & Titman (2006)",
           lambda p: p["Weighted Average Shares Growth"]),
    Factor("Capex growth", "Investment", -1,
           "a jump in capital spending is often followed by disappointment",
           "Titman, Wei & Xie (2004), simplified to one-year growth",
           capex_growth),
    Factor("Inventory change", "Investment", -1,
           "inventory piling up = goods not selling",
           "Thomas & Zhang (2002)",
           change_over_assets("Inventories")),
    Factor("Debt change", "Investment", -1,
           "borrowing to expand (new debt, scaled by assets)",
           "external-financing literature, e.g. Bradshaw, Richardson & Sloan (2006)",
           change_over_assets("Total debt")),
    Factor("Sales growth 1y", "Investment", -1,
           "'glamour' stocks with fast past growth are priced too optimistically",
           "Lakonishok, Shleifer & Vishny (1994)",
           lambda p: p["Revenue Growth"]),
    Factor("Sales growth 3y", "Investment", -1,
           "the same, over three years of per-share sales growth",
           "Lakonishok, Shleifer & Vishny (1994)",
           lambda p: p["3Y Revenue Growth (per Share)"]),
    Factor("Earnings change", "Investment", +1,
           "OPPOSITE logic: improving earnings keep surprising the market",
           "earnings momentum, Chan, Jegadeesh & Lakonishok (1996)",
           change_over_assets("Net Income")),
    Factor("R&D intensity", "Investment", +1,
           "the market undervalues R&D, which is expensed, not capitalised",
           "Chan, Lakonishok & Sougiannis (2001)",
           lambda p: ratio(p["R&D Expenses"], p["Market Cap"])),
]

# ---------------------------------------------------------------------------
# 4. SIZE & SAFETY - how big, and how safe, is the company?
#    Safety factors ask "how likely is this company to get into financial
#    trouble?". Theory is split: risk-based models say riskier stocks should
#    EARN MORE (compensation for risk); the evidence says financially fragile
#    stocks earn LESS (the "distress puzzle"). We follow the evidence: safer
#    = better (direction +1 for safety, -1 for debt).
# ---------------------------------------------------------------------------
NO_DEBT_RANK = 1e12   # "infinitely" safe: ranks above every real coverage ratio


def interest_coverage(p: pd.DataFrame) -> pd.Series:
    """EBIT / interest expense, with care for the zero-interest companies.

    25.6% of rows show zero interest expense, but only 43% of those have no
    debt. So:
      - no interest AND no debt -> genuinely debt-free: rank at the very top
      - no interest BUT debt    -> the interest figure is missing: leave blank
    """
    coverage = ratio(p["EBIT"], p["Interest Expense"])
    debt_free = (p["Interest Expense"] == 0) & (p["Total debt"] == 0)
    return coverage.mask(debt_free, NO_DEBT_RANK)


def altman_z(p: pd.DataFrame) -> pd.Series:
    """Altman (1968) bankruptcy score; below 1.81 = 'distress zone'.

    Built for MANUFACTURERS: banks have no working capital, so they are
    mostly missing here, and the score means little for them anyway.
    """
    assets = p["Total assets"].where(p["Total assets"] > 0)
    return (1.2 * p["Working Capital"] / assets
            + 1.4 * p["Retained earnings (deficit)"] / assets
            + 3.3 * p["EBIT"] / assets
            + 0.6 * ratio(p["Market Cap"], p["Total liabilities"])
            + 1.0 * p["Revenue"] / assets)


SIZE_SAFETY = [
    Factor("Market cap", "Size & safety", -1,
           "the size effect: smaller companies have historically earned more",
           "Banz (1981); Fama & French (1993), SMB",
           lambda p: p["Market Cap"]),
    Factor("Revenue", "Size & safety", -1,
           "the size effect, measured by sales",
           "Banz (1981)",
           lambda p: p["Revenue"]),
    Factor("Leverage", "Size & safety", -1,
           "less debt (lower equity multiplier) = a safer company",
           "Asness, Frazzini & Pedersen (2019), the 'safety' part of quality",
           lambda p: p["companyEquityMultiplier"]),
    Factor("Debt-to-equity", "Size & safety", -1,
           "borrowed money per dollar of shareholders' money",
           "classic balance-sheet ratio; Bhandari (1988) found the OPPOSITE sign",
           lambda p: ratio(p["Total debt"], p["Total shareholders equity"])),
    Factor("Interest coverage", "Size & safety", +1,
           "how many times operating profit covers the interest bill",
           "credit analysis standard",
           interest_coverage),
    Factor("Current ratio", "Size & safety", +1,
           "short-term assets per dollar of short-term debts (liquidity)",
           "credit analysis standard; one of Piotroski's nine tests",
           lambda p: p["currentRatio"]),
    Factor("Altman Z-score", "Size & safety", +1,
           "bankruptcy-risk score: higher = safer; fragile stocks earn LESS",
           "Altman (1968); distress puzzle: Dichev (1998), Campbell et al. (2008)",
           altman_z),
]

# ---------------------------------------------------------------------------
# 5. MOMENTUM - what has the price been doing?
#    The only family built from PRICES rather than financial statements.
#    All of it comes from earlier files' next_year_return (see
#    past_year_return), so it uses only prices known before the year we
#    predict. Note: the academic standard skips the most recent MONTH
#    ("12-1 momentum"); with yearly data we cannot - see FACTOR_CATALOG.md.
# ---------------------------------------------------------------------------
def industry_momentum(p: pd.DataFrame) -> pd.Series:
    """The MEDIAN past-year return of the stock's sector, in the same year.

    Every stock in a sector gets the same number, so there are only 11
    distinct values per year. The median, not the mean, so that a few
    data errors (+2,400,000% returns) cannot move it.
    """
    momentum = past_year_return(p)
    return momentum.groupby([p[YEAR], p["Sector"]]).transform("median")


def industry_adjusted_momentum(p: pd.DataFrame) -> pd.Series:
    """The stock's own past-year return MINUS its sector's median.

    Momentum = industry part + stock-specific part. This keeps only the
    stock-specific part, to see which of the two carries the signal.
    """
    return past_year_return(p) - industry_momentum(p)


def return_two_years_ago(p: pd.DataFrame) -> pd.Series:
    """Price change during the year BEFORE the report year (13-24 months ago).

    previous_year(..., years_back=2) of next_year_return: the 2015 row's
    next_year_return is the price change during 2016, which is attached to
    the 2017 row. The most recent year is skipped on purpose, so this does
    not overlap with momentum. Missing for 2014 and 2015 rows.
    """
    return previous_year(p, lambda q: q[RETURN], years_back=2)


MOMENTUM = [
    Factor("Momentum", "Momentum", +1,
           "stocks that rose over the past year tend to keep rising",
           "Jegadeesh & Titman (1993)",
           past_year_return),
    Factor("Industry momentum", "Momentum", +1,
           "sectors that rose over the past year tend to keep rising",
           "Moskowitz & Grinblatt (1999)",
           industry_momentum),
    Factor("Industry-adjusted momentum", "Momentum", +1,
           "the stock's past-year return relative to its own sector",
           "Moskowitz & Grinblatt (1999): stock momentum is largely industry momentum",
           industry_adjusted_momentum),
    Factor("Long-term reversal", "Momentum", -1,
           "big winners from longer ago tend to give some of it back",
           "De Bondt & Thaler (1985), who used 3-5 years; we can only reach 2",
           return_two_years_ago),
]

FACTORS = VALUE + QUALITY + INVESTMENT + SIZE_SAFETY + MOMENTUM
FAMILIES = list(dict.fromkeys(f.family for f in FACTORS))   # in the order above
FACTOR_NAMES = [f.name for f in FACTORS]
DIRECTION = {f.name: f.direction for f in FACTORS}


def raw_values(panel: pd.DataFrame, factors: list[Factor] = FACTORS) -> pd.DataFrame:
    """Each factor's raw value, before applying its direction."""
    values = pd.DataFrame({f.name: f.compute(panel) for f in factors}, index=panel.index)
    return values.replace([np.inf, -np.inf], np.nan)


def factor_scores(panel: pd.DataFrame, factors: list[Factor] = FACTORS) -> pd.DataFrame:
    """score = direction x raw value: for every factor, higher = better."""
    raw = raw_values(panel, factors)
    return raw * pd.Series({f.name: f.direction for f in factors})
