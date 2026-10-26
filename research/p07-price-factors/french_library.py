"""
french_library.py  (P7 - the reference factors from Ken French's library)
=========================================================================
P7 builds price factors (12-1 momentum, short-term reversal, low volatility)
from OUR data. To know whether our data and code are right, we compare them
with the published versions. Kenneth French's Data Library is the standard
reference: free, monthly back to 1926, used by almost every factor paper.

    python french_library.py

    STEP 1  Download four monthly CSV zips (kept, so a re-run reads the file)
    STEP 2  Parse: keep the MONTHLY block, skip the annual block and footer
    STEP 3  One table: every factor on one month-end date index
    STEP 4  Checks: date ranges, gaps, a few numbers we can sanity-check

Output (gitignored, under data/reference/):
    the four .zip files as downloaded
    french_monthly.parquet   one row per month, values in PERCENT as published

Columns:
    Mkt-RF SMB HML RMW CMA RF   Fama/French 5 Factors (2x3)
    Mom                         Momentum (prior 12-2 months)
    ST_Rev                      Short-term reversal (prior month)
    LT_Rev                      Long-term reversal (prior 60-13 months)

RF is French's one-month T-bill return. risk_free.py builds our own from the
Neon treasury table and compares the two.
"""

from __future__ import annotations

import io
import re
import urllib.request
import zipfile
from pathlib import Path

import pandas as pd

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
OUT = ROOT / "data" / "reference"

BASE = "https://mba.tuck.dartmouth.edu/pages/faculty/ken.french/ftp/"
FILES = {
    "5 factors (2x3)": "F-F_Research_Data_5_Factors_2x3_CSV.zip",
    "momentum": "F-F_Momentum_Factor_CSV.zip",
    "short-term reversal": "F-F_ST_Reversal_Factor_CSV.zip",
    "long-term reversal": "F-F_LT_Reversal_Factor_CSV.zip",
}

# French marks a missing value with -99.99 or -999.
MISSING = {-99.99, -999.0}

# A monthly data row starts with a YYYYMM date; annual rows start with YYYY.
MONTH_ROW = re.compile(r"^\s*(\d{6})\s*,")

# What to notice in each step, written AFTER running.
PARSE_NOTES = (
    "  -> Every CSV is three blocks: a text header, the MONTHLY table, then an\n"
    "     'Annual Factors' table and a copyright line. Reading the file with a\n"
    "     plain read_csv would mix 1964 (a year) in with 196407 (a month). We\n"
    "     keep only rows whose date has six digits, and stop at the first line\n"
    "     after the table that is not one.\n"
    "  -> No -99.99 / -999 missing codes appear in these four files.\n"
    "  -> Small slip in French's own text: the LT_Rev header says it 'contains a\n"
    "     momentum factor' - copied from the momentum file. The numbers are\n"
    "     the reversal factor (prior months -60 to -13)."
)
TABLE_NOTES = (
    "  -> The factors do not start together: Mom and ST_Rev begin in 1926-27,\n"
    "     LT_Rev in 1931 (it needs 5 years of history), the five factors in\n"
    "     1963-07 (they need COMPUSTAT accounting data). Over our 2004+ sample\n"
    "     every column is complete.\n"
    "  -> All files were built from the same CRSP update, so they END in the\n"
    "     same month - about two months before today (French updates monthly\n"
    "     with a lag). Our last month will be later than his."
)
CHECK_NOTES = (
    "  -> The numbers match what we know happened: Oct 2008 Mkt-RF about -17%,\n"
    "     Mar 2020 about -13%, and the 2009 'momentum crash' (Mom about -34% in\n"
    "     April 2009, after the March rebound) - momentum's famous worst months.\n"
    "  -> RF is close to zero in 2009-2015 and 2020-21 (rates at zero), and near\n"
    "     0.4% a month in 2023-24 (5% a year). risk_free.py checks it against\n"
    "     the treasury yields in Neon.\n"
    "  -> One month to keep an eye on: July 2026. RMW +11.07% is the largest RMW\n"
    "     month since 2004 (about 5 standard deviations), together with Mom -12.2%\n"
    "     and ST_Rev +9.5%. It is French's published number, not a parsing slip\n"
    "     (the row reads the same in the CSV), but recent months can be revised\n"
    "     in his next update - delete the zips and re-run before P7's final check."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


# ===========================================================================
# STEP 1 - DOWNLOAD
# ===========================================================================
def download() -> dict[str, Path]:
    banner("STEP 1 - DOWNLOAD: FOUR MONTHLY CSV ZIPS FROM THE FRENCH LIBRARY")
    paths = {}
    for name, file in FILES.items():
        path = OUT / file
        if path.exists():
            how = "cached"
        else:
            req = urllib.request.Request(BASE + file, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=60) as resp:
                path.write_bytes(resp.read())
            how = "downloaded"
        paths[name] = path
        print(f"  {name:<20} {file:<40} {path.stat().st_size:>7,} bytes  ({how})")
    return paths


# ===========================================================================
# STEP 2 - PARSE
# ===========================================================================
def read_monthly(path: Path) -> pd.DataFrame:
    """The monthly block of one French CSV, indexed by month-end date."""
    with zipfile.ZipFile(path) as z:
        (member,) = z.namelist()
        lines = z.read(member).decode("latin-1").splitlines()

    # The column header is the first line that starts with a comma
    # (",Mkt-RF,SMB,..."); the monthly rows follow it.
    start = next(i for i, line in enumerate(lines) if line.startswith(","))
    columns = [c.strip() for c in lines[start].split(",")[1:]]
    rows = []
    for line in lines[start + 1:]:
        if not MONTH_ROW.match(line):
            break   # a blank line, then "Annual Factors:"
        rows.append(line)

    df = pd.read_csv(io.StringIO("\n".join(rows)), header=None,
                     names=["yyyymm", *columns], skipinitialspace=True)
    df["date"] = pd.to_datetime(df["yyyymm"].astype(str), format="%Y%m") + pd.offsets.MonthEnd(0)
    df = df.drop(columns="yyyymm").set_index("date").astype(float)
    return df.mask(df.isin(MISSING))


def parse(paths: dict[str, Path]) -> dict[str, pd.DataFrame]:
    banner("STEP 2 - PARSE: KEEP THE MONTHLY BLOCK, SKIP ANNUAL ROWS AND FOOTER")
    tables = {}
    for name, path in paths.items():
        df = read_monthly(path)
        tables[name] = df
        print(f"  {name:<20} {len(df):>5,} months  {df.index.min():%Y-%m} .. "
              f"{df.index.max():%Y-%m}  missing {int(df.isna().sum().sum())}  "
              f"columns {', '.join(df.columns)}")
    if PARSE_NOTES:
        print(f"\nWhat to notice:\n{PARSE_NOTES}")
    return tables


# ===========================================================================
# STEP 3 - ONE TABLE
# ===========================================================================
def combine(tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    banner("STEP 3 - ONE TABLE: EVERY FACTOR ON ONE MONTH-END INDEX")
    df = pd.concat(tables.values(), axis=1, join="outer", sort=True)
    df.index.name = "date"

    # A month missing inside a column's own range would be a parsing error.
    full = pd.date_range(df.index.min(), df.index.max(), freq="ME")
    print(f"  {len(df):,} months, {df.index.min():%Y-%m} .. {df.index.max():%Y-%m}; "
          f"calendar months in that range: {len(full):,}\n")
    print(f"  {'column':<8} {'first':>8} {'last':>8} {'months':>7} {'gaps':>5} "
          f"{'mean %':>7} {'std %':>6}")
    for col in df.columns:
        s = df[col].dropna()
        inside = pd.date_range(s.index.min(), s.index.max(), freq="ME")
        print(f"  {col:<8} {s.index.min():%Y-%m} {s.index.max():%Y-%m} {len(s):>7,} "
              f"{len(inside) - len(s):>5} {s.mean():>7.2f} {s.std():>6.2f}")

    since = df.loc["2004":]
    print(f"\n  From 2004: {len(since)} months, missing values: {int(since.isna().sum().sum())}")
    if TABLE_NOTES:
        print(f"\nWhat to notice:\n{TABLE_NOTES}")
    return df


# ===========================================================================
# STEP 4 - CHECKS
# ===========================================================================
def checks(df: pd.DataFrame) -> None:
    banner("STEP 4 - CHECKS: DO THE NUMBERS MATCH WHAT WE KNOW HAPPENED?")
    print("  Worst months since 2004 (percent):")
    since = df.loc["2004":]
    for col in ["Mkt-RF", "Mom", "ST_Rev"]:
        worst = since[col].nsmallest(3)
        print(f"    {col:<7} " + "   ".join(f"{d:%Y-%m} {v:+6.2f}" for d, v in worst.items()))

    print("\n  RF (percent per month), yearly average:")
    rf = since["RF"].groupby(since.index.year).mean()
    for chunk in range(0, len(rf), 8):
        part = rf.iloc[chunk:chunk + 8]
        print("    " + "  ".join(f"{y} {v:.2f}" for y, v in part.items()))

    print("\n  Last 3 months:")
    print(df.tail(3).to_string(float_format=lambda v: f"{v:6.2f}"))
    if CHECK_NOTES:
        print(f"\nWhat to notice:\n{CHECK_NOTES}")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    paths = download()
    tables = parse(paths)
    df = combine(tables)
    checks(df)
    df.to_parquet(OUT / "french_monthly.parquet")
    print(f"\nSaved -> {OUT / 'french_monthly.parquet'}")


if __name__ == "__main__":
    main()
