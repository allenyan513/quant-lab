"""FX rates (fx_daily table): how many dollars 1 unit of this currency is worth.

Amounts in statements are in the statement currency (currency column; about 3% of companies are not in USD), while
prices and market caps are in USD. Features use this table to convert statement amounts to USD.

Source: FMP's FX daily bars historical-price-eod/light, with code written as USD*** (how many *** per 1 dollar), and we
store its reciprocal.
Not ***USD: small currencies would have only two significant digits (VNDUSD is 0.000039). FX has rows on weekends too;
we keep only days the NYSE is open.
Known date = that day (knowable at that day's close). The FX day ends at 17:00 Eastern, and the daily update fetches
after 16:30, so that day's value may still change slightly;
when the last 5 trading days are refetched the next day, the new value wins (same as prices).

Covers all currencies seen in statements (excluding USD). Newly seen currencies fetch the full history from FX_START.
"""
from datetime import date

import pandas as pd

from quantlab.contracts.schemas import TABLES
from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient, date_windows

COLUMNS = list(TABLES["fx_daily"].columns)
FX_START = date(2006, 1, 1)
ENDPOINT = "historical-price-eod/light"
# One call returns at most 5,000 rows. FX has more rows per year than stocks (some currencies have weekend rows too, up
# to about 365 rows a year),
# so each date segment must be counted in calendar days and is shorter than the price segments: date_windows converts at
# 252 rows a year, so here we give 5,000 x 252 / 366
WINDOW = 3400


def fetch(fmp: FmpClient, currencies: list[str], first: date, last: date) -> tuple[pd.DataFrame, list[str]]:
    """FX rates of these currencies for first..last. Returns (rows of fx_daily, currencies that could not be fetched).
    One call per currency per date segment."""
    frames, failed = [], set()
    for lo, hi in date_windows(first, last, WINDOW):
        params = [{"symbol": f"USD{c}", "from": lo.isoformat(), "to": hi.isoformat()} for c in currencies]
        for p, got in fmp.get_many(ENDPOINT, params):
            if got is None:
                failed.add(p["symbol"][3:])
            elif got:
                frames.append(fx_rows(p["symbol"][3:], got))
    frames = [f for f in frames if len(f)]
    out = pd.concat(frames, ignore_index=True).drop_duplicates(["currency", "date"]) if frames else \
        pd.DataFrame(columns=COLUMNS)
    return out, sorted(failed)


def fx_rows(currency: str, rows: list[dict]) -> pd.DataFrame:
    """One currency's USD*** daily bars -> rows of fx_daily (usd_per_unit = 1 / price). Pure function.
    Rows on non-trading days or with a non-positive price are dropped."""
    d = pd.DataFrame(rows)
    if d.empty or "date" not in d:
        return pd.DataFrame(columns=COLUMNS)
    price = pd.to_numeric(d.get("price", d.get("close")), errors="coerce")
    out = pd.DataFrame({"currency": currency, "date": pd.to_datetime(d["date"], errors="coerce"), "usd_per_unit": 1 / price})
    ok = out["date"].notna() & (price > 0)
    out = out[ok]
    out = out[[x.year >= 1960 and cal.is_session(x.date()) for x in out["date"]]]
    out = out.drop_duplicates("date").sort_values("date")
    return out.assign(known_date=out["date"])[COLUMNS].reset_index(drop=True)


def used_currencies(statements: pd.DataFrame) -> list[str]:
    """Currencies seen in statements (excluding USD and nulls), sorted. statements only needs a currency column."""
    c = statements["currency"].dropna().astype(str).str.upper().str.strip()
    return sorted(set(c[(c != "") & (c != "USD")]))
