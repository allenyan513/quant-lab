"""
download_iv.py  (P14.1 - daily implied volatility from Interactive Brokers)
============================================================================
IB Gateway must be running and logged in, with the API on port 4001 and
"Read-Only API" ticked: this script only reads, it cannot place orders.

    python download_iv.py sample     5 companies, to look at
    caffeinate -i python -u download_iv.py > output_download_iv.log 2>&1

Companies: every CIK the monthly panel (P6) has as eligible and worth $10B+
in some study month (2021-01 ..) - 1,032. Two daily series each, one request
apiece, back to 2020-10 ("6 Y"):
    OPTION_IMPLIED_VOLATILITY  IB's 30-day implied volatility of the stock,
                               from its options (open/high/low/close a day)
    HISTORICAL_VOLATILITY      IB's 30-day realised volatility of the stock
IB has no contract at all for a delisted stock (P14.0 coverage test: 0 of
21, TWTR and ATVI included), so the ~94 companies that left are recorded as
"no contract" - the survivorship gap calibrate_survivors.py measures.

Saves data/p14/ib/<cik>.parquet (date, iv_open, iv_high, iv_low, iv, hv) and
data/p14/ib_status.parquet (one row per company: what IB returned). Runs
again from where it stopped: companies already in the status file are skipped.
"""

from __future__ import annotations

import asyncio
import sys
import time
from pathlib import Path

import pandas as pd
from ib_async import IB, Stock, util

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
PANEL = ROOT / "data" / "p6" / "monthly_panel.parquet"
PROFILES = ROOT / "data" / "p6" / "profiles.parquet"
OUT = ROOT / "data" / "p14"
BARS = OUT / "ib"
STATUS = OUT / "ib_status.parquet"
PORT, CLIENT_ID = 4001, 741
DURATION = "6 Y"              # back to 2020-10: three months before the study starts
LARGE = 1e10
WORKERS = 3                   # in flight; IB answers them one by one anyway (8 only made each wait ~2 min)
SAMPLE = ["AAPL", "BRK-A", "JPM", "DOCU", "TWTR"]


def universe() -> pd.DataFrame:
    """One row per company that was eligible and $10B+ in a study month: its latest ticker."""
    p = pd.read_parquet(PANEL, columns=["date", "symbol", "ticker", "exchange", "mcap", "eligible", "in_study"])
    big = p[p.in_study & p.eligible & (p.mcap >= LARGE)].symbol.unique()
    last = p[p.symbol.isin(big)].sort_values("date").groupby("symbol").last()
    names = pd.read_parquet(PROFILES).drop_duplicates("cik").set_index("cik").companyName
    u = last[["ticker", "exchange", "date"]].rename(columns={"date": "last_month"})
    u["fmp_name"] = names.reindex(u.index)
    return u.rename_axis("cik").reset_index()


def ib_symbol(ticker: str) -> str:
    """FMP writes share classes with a dash (BRK-B), IB with a space (BRK B)."""
    return ticker.replace("-", " ")


async def contract(ib: IB, row: pd.Series) -> Stock | None:
    """The stock's IB contract: SMART routing; if that is ambiguous, pin the primary exchange."""
    for primary in ["", row.exchange if row.exchange in ("NYSE", "NASDAQ", "AMEX") else ""]:
        c = Stock(ib_symbol(row.ticker), "SMART", "USD", primaryExchange=primary)
        found = await ib.qualifyContractsAsync(c)
        if found and isinstance(found[0], Stock) and found[0].conId:
            return found[0]
    return None


async def bars(ib: IB, c: Stock, what: str) -> pd.DataFrame:
    got = await ib.reqHistoricalDataAsync(c, endDateTime="", durationStr=DURATION, barSizeSetting="1 day",
                                          whatToShow=what, useRTH=True, formatDate=1, timeout=180)
    df = util.df(got)
    return pd.DataFrame() if df is None else df


async def one(ib: IB, row: pd.Series, gate: asyncio.Semaphore) -> dict:
    async with gate:
        t0 = time.time()
        r = {"cik": row.cik, "ticker": row.ticker, "fmp_name": row.fmp_name, "last_month": row.last_month}
        c = await contract(ib, row)
        if c is None:
            return r | {"status": "no contract", "secs": time.time() - t0}
        details = await ib.reqContractDetailsAsync(c)
        r |= {"conId": c.conId, "ib_name": details[0].longName if details else None,
              "primary": c.primaryExchange}
        iv, hv = await bars(ib, c, "OPTION_IMPLIED_VOLATILITY"), await bars(ib, c, "HISTORICAL_VOLATILITY")
        r |= {"iv_n": len(iv), "hv_n": len(hv), "secs": time.time() - t0}
        if len(iv) == 0 and len(hv) == 0:
            return r | {"status": "no bars"}
        out = pd.DataFrame(columns=["date"])
        if len(iv):
            out = iv[["date", "open", "high", "low", "close"]].rename(
                columns={"open": "iv_open", "high": "iv_high", "low": "iv_low", "close": "iv"})
            r["iv_first"] = pd.Timestamp(iv.date.min())
        if len(hv):
            out = out.merge(hv[["date", "close"]].rename(columns={"close": "hv"}), on="date", how="outer")
        out["date"] = pd.to_datetime(out.date)
        out.sort_values("date").to_parquet(BARS / f"{row.cik}.parquet", index=False)
        return r | {"status": "ok" if len(iv) else "no iv"}


async def run(todo: pd.DataFrame, done: list[dict]) -> None:
    ib = IB()
    await ib.connectAsync("127.0.0.1", PORT, clientId=CLIENT_ID, readonly=True, timeout=20)
    gate = asyncio.Semaphore(WORKERS)
    t0 = time.time()
    tasks = [asyncio.ensure_future(one(ib, row, gate)) for _, row in todo.iterrows()]
    for i, fut in enumerate(asyncio.as_completed(tasks), 1):
        try:
            done.append(await fut)
        except Exception as e:                        # one company failing must not stop the rest
            print(f"  ERROR {type(e).__name__}: {e}")
        if i % 50 == 0 or i == len(tasks):
            rate = (time.time() - t0) / i
            print(f"  {i:,} / {len(tasks):,}  ~{rate * (len(tasks) - i) / 60:.0f} min left"
                  f" | {rate:.1f} s per company overall", flush=True)
            pd.DataFrame(done).to_parquet(STATUS, index=False)
    ib.disconnect()


def main() -> None:
    BARS.mkdir(parents=True, exist_ok=True)
    u = universe()
    print(f"Companies eligible and $10B+ in some study month: {len(u):,}")
    if len(sys.argv) > 1 and sys.argv[1] == "sample":
        u = u[u.ticker.isin(SAMPLE)]
    done = pd.read_parquet(STATUS).to_dict("records") if STATUS.exists() else []
    todo = u[~u.cik.isin({d["cik"] for d in done})]
    print(f"Already done: {len(done):,}; to do now: {len(todo):,} ({WORKERS} at a time)\n")
    asyncio.run(run(todo, done))
    s = pd.DataFrame(done)
    print("\nWhat IB returned:")
    print(s.status.value_counts().to_string())
    ok = s[s.status == "ok"]
    if len(ok):
        print(f"\nSeconds per company (one at a time): median {ok.secs.median():.1f}, max {ok.secs.max():.1f}")
        print(f"First implied volatility: median {ok.iv_first.median():%Y-%m-%d}, "
              f"{(ok.iv_first <= '2021-01-04').mean():.0%} from before the study starts")
    print("\nDONE.")


if __name__ == "__main__":
    main()
