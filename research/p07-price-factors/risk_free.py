"""
risk_free.py  (P7 - our own monthly risk-free rate)
===================================================
A Sharpe ratio (P8) is excess return over risk: the portfolio's return MINUS
what a riskless T-bill paid in the same month. French publishes one (RF), but
it ends about two months before today. We build our own from the daily
treasury yields in the Neon dev database, and check it against his.

    python risk_free.py

    STEP 1  Read daily 3-month yields (m3) from Neon - SELECT only
    STEP 2  One yield per month: the last trading day of the month
    STEP 3  Yield to monthly return, dated by the month it is EARNED in
    STEP 4  Compare with French's RF, month by month

Timing: a T-bill bought on the last day of month t-1 pays a rate fixed THAT
day, over month t. So the row dated month t uses the yield from the end of
month t-1 - the same convention as French's RF, and the reason we already
have a rate for the current month. STEP 4 shows the other alignment too.

Output: data/reference/risk_free.parquet (gitignored)
    date        month-end of the month the return is earned in (index)
    yield_day   the day the yield was read (last trading day of month t-1)
    m3          3-month constant-maturity yield, percent per year
    rf          monthly return as a decimal: (1 + m3/100) ** (1/12) - 1

The connection string is NEON_URL in ../../.env. It holds a password, so it is
read in code and never printed.
"""

from __future__ import annotations

from datetime import date
from pathlib import Path

import pandas as pd
import psycopg2

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
OUT = ROOT / "data" / "reference"
FRENCH = OUT / "french_monthly.parquet"   # from french_library.py

FIRST_MONTH = "2003-01"   # first month the return is earned in
# A month's last trading day is never more than a long weekend before the
# calendar month-end; a bigger gap means days are missing from the table.
MAX_GAP_DAYS = 4

# What to notice in each step, written AFTER running.
READ_NOTES = (
    "  -> The table is close to complete: about 250 trading days every year.\n"
    "  -> Only 4 days have a row but no m3. 2010-10-11 is Columbus Day: the\n"
    "     bond market was closed and the whole row is empty. The three in\n"
    "     December 2008 sit between days of 0.01-0.03% - bills near or below\n"
    "     zero, a blank in the source, not our bug. None of the four is a\n"
    "     month-end, so no month's rate is affected (STEP 2)."
)
MONTH_NOTES = (
    "  -> The last trading day is at most 3 days before the calendar month-end\n"
    "     (a weekend, or a weekend plus a holiday) - no month is short of data.\n"
    "  -> The yield path tells the rate story: ~1% in 2003, 5% in 2006-07, zero\n"
    "     from late 2008 to 2015 and again in 2020-21, then 5% in 2023-24."
)
RETURN_NOTES = (
    "  -> Compounding vs the simple y/12 differs by at most 0.012 percentage\n"
    "     points a month (at 5.4% a year) - about the same size as the gap to\n"
    "     French in STEP 4, so it is worth doing the exact version.\n"
    "  -> The last row is the CURRENT month: its rate was fixed at the end of\n"
    "     last month, so it is already known. French's RF stops two months\n"
    "     earlier; from here on, P8 has to use ours."
)
COMPARE_NOTES = (
    "  -> Dated by the month it is earned in (t-1 yield), ours tracks French\n"
    "     closely: correlation 0.994, mean gap 0.012 percentage points a month\n"
    "     (median 0.008). Same-month dating does worse (0.986, 0.016): it uses\n"
    "     a yield that was not known when the month began.\n"
    "  -> Ours is a little HIGHER in 73% of months (1.75% vs 1.68% a year over\n"
    "     2003-2026). French uses a ONE-month bill (from 2024-06 the ICE BofA\n"
    "     1-month index), we use the 3-month yield, and a 3-month bill pays a\n"
    "     bit more when rates are expected to rise - the largest positive gaps\n"
    "     are the 2022-23 hikes (2022-07 +0.06, 2022-11 +0.06, 2023-05 +0.06).\n"
    "  -> 2008 gaps go BOTH ways (Jan +0.07, Apr/May -0.06): in the Bear\n"
    "     Stearns months the bill market was in flight-to-safety chaos and the\n"
    "     3-month yield jumped day to day, so a one-day month-end snapshot can\n"
    "     sit far from a 1-month bill's return over the month.\n"
    "  -> For a Sharpe ratio this is negligible: 0.07% a year, against\n"
    "     long-short spreads measured in whole percent."
)


def banner(title: str) -> None:
    print("\n" + "=" * 78)
    print(title)
    print("=" * 78)


def read_env(name: str) -> str:
    """One value from ../../.env (KEY=value lines). Never printed."""
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit(f"{name} is missing from {ROOT / '.env'}")


# ===========================================================================
# STEP 1 - READ
# ===========================================================================
def read_yields() -> pd.Series:
    banner("STEP 1 - READ: DAILY 3-MONTH TREASURY YIELDS FROM NEON (SELECT ONLY)")
    # The yield that sets the first month's return is from the end of the
    # month BEFORE it, so start reading one month early.
    start = (pd.Period(FIRST_MONTH, "M") - 1).start_time.date()
    with psycopg2.connect(read_env("NEON_URL")) as conn, conn.cursor() as cur:
        cur.execute("select min(day), max(day), count(*) from data_treasury_yields")
        first, last, total = cur.fetchone()
        cur.execute("select day, m3 from data_treasury_yields where day >= %s order by day",
                    (start,))
        rows = cur.fetchall()
    conn.close()   # psycopg2's `with` ends the transaction, not the connection

    print(f"  Table data_treasury_yields: {total:,} daily rows, {first} .. {last}")
    df = pd.DataFrame(rows, columns=["day", "m3"])
    df["day"] = pd.to_datetime(df["day"])
    s = df.set_index("day")["m3"]
    print(f"  Read from {start}: {len(s):,} days, m3 missing on {s.isna().sum()}: "
          f"{', '.join(f'{d:%Y-%m-%d}' for d in s.index[s.isna()]) or '-'}")
    # Only whole years: the first (we start in December) and the current
    # one are part years.
    per_year = s.dropna().groupby(s.dropna().index.year).size().iloc[1:-1]
    print(f"  Trading days with m3 per whole year {per_year.index[0]}-{per_year.index[-1]}: "
          f"min {per_year.min()} ({per_year.idxmin()}), max {per_year.max()} ({per_year.idxmax()})")
    if READ_NOTES:
        print(f"\nWhat to notice:\n{READ_NOTES}")
    return s.dropna()


# ===========================================================================
# STEP 2 - ONE YIELD PER MONTH
# ===========================================================================
def month_end_yields(s: pd.Series) -> pd.DataFrame:
    banner("STEP 2 - ONE YIELD PER MONTH: THE LAST TRADING DAY OF EACH MONTH")
    month = s.index.to_period("M")
    last_day = s.groupby(month).apply(lambda g: g.index.max())
    m = pd.DataFrame({"yield_day": last_day, "m3": s.loc[last_day.values].values},
                     index=last_day.index)

    # The current month has not ended: its "last day" is just the latest one.
    today = pd.Period(date.today(), "M")
    if m.index[-1] >= today:
        print(f"  Dropped {m.index[-1]}: the month is not over "
              f"(latest day {m['yield_day'].iloc[-1]:%Y-%m-%d}).")
        m = m.iloc[:-1]

    gap = (m.index.to_timestamp(how="end").normalize() - m["yield_day"]).dt.days
    print(f"  {len(m)} month-ends, {m.index[0]} .. {m.index[-1]}")
    print(f"  Days between the last trading day and the calendar month-end: "
          f"{dict(sorted(gap.value_counts().items()))}")
    bad = gap[gap > MAX_GAP_DAYS]
    if len(bad):
        print(f"  WARNING - months short of data: {', '.join(str(p) for p in bad.index)}")

    print("\n  Month-end m3 (percent per year), every December:")
    dec = m[m.index.month == 12]["m3"]
    for chunk in range(0, len(dec), 8):
        part = dec.iloc[chunk:chunk + 8]
        print("    " + "  ".join(f"{p.year} {v:4.2f}" for p, v in part.items()))
    if MONTH_NOTES:
        print(f"\nWhat to notice:\n{MONTH_NOTES}")
    return m


# ===========================================================================
# STEP 3 - MONTHLY RETURN
# ===========================================================================
def monthly_return(m: pd.DataFrame) -> pd.DataFrame:
    banner("STEP 3 - YIELD TO MONTHLY RETURN, DATED BY THE MONTH IT IS EARNED IN")
    rf = m.copy()
    rf["rf"] = (1 + rf["m3"] / 100) ** (1 / 12) - 1
    # Yield at the end of month t-1 -> return earned in month t.
    rf.index = (rf.index + 1).to_timestamp(how="end").normalize()
    rf.index.name = "date"
    rf = rf.loc[FIRST_MONTH:]

    simple = rf["m3"] / 100 / 12
    print(f"  {len(rf)} months, {rf.index[0]:%Y-%m} .. {rf.index[-1]:%Y-%m}")
    print(f"  rf per month: mean {rf['rf'].mean():.4%}, min {rf['rf'].min():.4%}, "
          f"max {rf['rf'].max():.4%}")
    print(f"  Compounded vs simple y/12: largest difference "
          f"{(simple - rf['rf']).abs().max() * 100:.4f} percentage points")
    print("\n  First and last rows:")
    show = pd.concat([rf.head(2), rf.tail(3)])
    print(show.to_string(formatters={"yield_day": "{:%Y-%m-%d}".format,
                                     "m3": "{:.2f}".format, "rf": "{:.5f}".format}))
    if RETURN_NOTES:
        print(f"\nWhat to notice:\n{RETURN_NOTES}")
    return rf


# ===========================================================================
# STEP 4 - COMPARE WITH FRENCH
# ===========================================================================
def compare(rf: pd.DataFrame) -> None:
    banner("STEP 4 - COMPARE WITH FRENCH'S RF, MONTH BY MONTH (PERCENT PER MONTH)")
    french = pd.read_parquet(FRENCH)["RF"]
    ours = rf["rf"] * 100   # French publishes percent

    # Two alignments: ours as built (t-1 yield), and one month later
    # (the yield read at the end of the SAME month).
    same_month = ours.shift(-1)
    for name, s in [("earned-in month (t-1 yield)", ours),
                    ("same month (t yield)", same_month)]:
        both = pd.concat([s, french], axis=1, keys=["ours", "french"], sort=True).dropna()
        diff = both["ours"] - both["french"]
        print(f"  {name:<28} {len(both)} months  corr {both.corr().iloc[0, 1]:.4f}  "
              f"mean abs diff {diff.abs().mean():.4f}  mean diff {diff.mean():+.4f}")

    both = pd.concat([ours, french], axis=1, keys=["ours", "french"], sort=True).dropna()
    both["diff"] = both["ours"] - both["french"]
    print(f"\n  Using the earned-in dating, {both.index[0]:%Y-%m} .. {both.index[-1]:%Y-%m}:")
    print(f"  ours > French in {(both['diff'] > 0).mean():.0%} of months; "
          f"|diff| median {both['diff'].abs().median():.4f}, "
          f"90th pct {both['diff'].abs().quantile(0.9):.4f}")

    print("\n  By year (mean of each, and mean abs diff):")
    by = both.groupby(both.index.year)
    yearly = pd.DataFrame({"ours": by["ours"].mean(), "french": by["french"].mean(),
                           "abs diff": by["diff"].apply(lambda d: d.abs().mean())})
    print(yearly.to_string(float_format=lambda v: f"{v:7.3f}"))

    print("\n  Largest gaps:")
    top = both.reindex(both["diff"].abs().sort_values(ascending=False).index).head(6)
    print(top.to_string(float_format=lambda v: f"{v:+7.3f}"))

    annual = ((1 + both[["ours", "french"]] / 100).prod() ** (12 / len(both)) - 1) * 100
    print(f"\n  Compounded per year over the overlap: ours {annual['ours']:.2f}%, "
          f"French {annual['french']:.2f}%")
    if COMPARE_NOTES:
        print(f"\nWhat to notice:\n{COMPARE_NOTES}")


def main() -> None:
    OUT.mkdir(parents=True, exist_ok=True)
    daily = read_yields()
    m = month_end_yields(daily)
    rf = monthly_return(m)
    rf.to_parquet(OUT / "risk_free.parquet")
    compare(rf)
    print(f"\nSaved -> {OUT / 'risk_free.parquet'}")


if __name__ == "__main__":
    main()
