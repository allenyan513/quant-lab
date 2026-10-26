"""
stock_data.py  (P1 - copied unchanged from P0)
=======================
Loads the five yearly files of the Kaggle dataset "200+ Financial Indicators
of US Stocks (2014-2018)" into ONE table, with one row per company per year.

Each yearly file describes companies' annual reports for that year, plus how
the stock price moved during the FOLLOWING year:

    2014_Financial_Data.csv   reports for 2014 + price change during 2015
    ...
    2018_Financial_Data.csv   reports for 2018 + price change during 2019

The price-change column has a different name in every file ("2015 PRICE VAR
[%]", "2016 PRICE VAR [%]", ...), so we rename it to one common name and add
a `year` column. After that, the five files stack neatly into a "panel".

Download the data first:   python ../download_data.py
"""

from __future__ import annotations

from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
DATA_DIR = HERE.parent.parent / "data" / "raw"

# Report years. The price change we predict is always the year AFTER.
YEARS = list(range(2014, 2019))

# The 20 ratios chosen in ML Assignment 1 and used by v1/v4.
CORE_FEATURES = [
    "R&D to Revenue",
    "grossProfitMargin",
    "SG&A to Revenue",
    "Stock-based compensation to Revenue",
    "netProfitMargin",
    "Free Cash Flow margin",
    "assetTurnover",
    "Inventory Turnover",
    "fixedAssetTurnover",
    "Receivables Turnover",
    "companyEquityMultiplier",
    "debtRatio",
    "currentRatio",
    "Capex to Revenue",
    "Intangibles to Total Assets",
    "Dividend Yield",
    "payoutRatio",
    "Price to Sales Ratio",
    "Earnings Yield",
    "Revenue",
]

# Common names for the columns that change name from file to file.
RETURN = "next_year_return"   # % price change during the year after the report
TARGET = "Class"              # the dataset's label: 1 = that change was > 0
YEAR = "year"                 # the report year
SECTOR = "Sector"

# Same row-cleaning rule as v1/v4, applied within each year: a company must
# report at least 15 of the core 20 ratios, and exact duplicates are removed.
MIN_REPORTED_FEATURES = 15


def load_year(year: int) -> pd.DataFrame:
    """One yearly file, with the common column names."""
    path = DATA_DIR / f"{year}_Financial_Data.csv"
    if not path.exists():
        raise SystemExit(f"\nMissing {path}.\nDownload the data first:  "
                         "python ../download_data.py\n")
    df = pd.read_csv(path).rename(columns={
        "Unnamed: 0": "Ticker",
        f"{year + 1} PRICE VAR [%]": RETURN,
    })
    # .copy() first: read_csv hands back a frame made of many small blocks,
    # and pandas warns when a column is added to one.
    df = df.copy()
    df[YEAR] = year
    return df


def clean_year(df: pd.DataFrame) -> pd.DataFrame:
    """v1's two cleaning rules. Both look at each row on its own."""
    df = df.dropna(subset=CORE_FEATURES, thresh=MIN_REPORTED_FEATURES)
    return df.drop_duplicates(subset=CORE_FEATURES, keep="first")


def load_panel(clean: bool = True) -> pd.DataFrame:
    """All five years stacked: one row per (company, report year)."""
    years = [load_year(year) for year in YEARS]
    if clean:
        years = [clean_year(df) for df in years]
    return pd.concat(years, ignore_index=True).copy()
