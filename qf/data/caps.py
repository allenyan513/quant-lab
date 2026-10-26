"""Market caps that are wrong enough to make a small company look $10B+.

P6 (and FMP's own daily series) sometimes multiply a real price by a later
share count, use a split-adjusted price, or price a preferred share as the
common (P14 check_mcap.py: DGLY $170B, NAKA $305B). No rule separates them
from real companies cleanly - every rule tried also drops real ones whose
reported shares lag (SIRI, NLY, IBKR after a split or with several share
classes) or whose float is tiny (BRK-A, CQP, CNA) - so the verdicts are kept
by hand:

  cap_reviews.csv  each company and month range looked at: `wrong` ranges get
                   `eligible` False in Data(universe="qf"); `real` ranges
                   silence the `shares` check, and the `jump` check in the
                   months that were looked at (jump_seen)
  suspects()       what the checks flag in one month that has no verdict
                   yet: printed by every `qf data update` and by
                   `python -m qf data check-caps`, never dropped by itself
  add()            write one verdict the way a person would (the web's
                   data quality page uses it); you review `git diff`

The verdicts are hindsight about the data, not about returns: each was judged
from what was visible at the time (a price that only makes sense split-
adjusted, reported shares x price, turnover).
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

import numpy as np
import pandas as pd

REVIEWS = Path(__file__).with_name("cap_reviews.csv")
LARGE = 10e9
SHARES_X = 3.0            # cap more than 3x the latest reported shares x price ...
SHARES_TURNOVER = 0.01    # ... and under 1% of it traded a day (P14's fakes: median 0.04%)
JUMP_X = 1.5              # cap grew 1.5x more than the month's return explains (SPCX 2026-09: 2.0x)


def reviews(path: Path | str | None = None) -> pd.DataFrame:
    """sid, ticker, first, last (monthly Periods; last NaT = open), verdict, reason.
    path: REVIEWS, looked up when called (tests point it at a copy)."""
    path = REVIEWS if path is None else path
    r = pd.read_csv(path, comment="#", dtype=str, keep_default_na=False)
    bad = set(r["verdict"]) - {"wrong", "real"}
    if bad:
        raise ValueError(f"{path}: verdict is 'wrong' or 'real', not {sorted(bad)}")
    r["first"] = pd.PeriodIndex(r["first"], freq="M")
    r["last"] = pd.PeriodIndex(r["last"].replace("", None), freq="M")
    return r


def judged(monthly: pd.DataFrame, verdict: str, rev: pd.DataFrame | None = None) -> np.ndarray:
    """True for each (sid, month) row inside a range with this verdict."""
    rev = reviews() if rev is None else rev
    rev = rev[rev["verdict"] == verdict]
    r = monthly[["sid", "month"]].reset_index(drop=True).reset_index().merge(rev, on="sid")
    inside = (r["month"] >= r["first"]) & (r["last"].isna() | (r["month"] <= r["last"]))
    out = np.zeros(len(monthly), dtype=bool)
    out[r.loc[inside, "index"].to_numpy()] = True
    return out


def is_bad(monthly: pd.DataFrame, rev: pd.DataFrame | None = None) -> np.ndarray:
    return judged(monthly, "wrong", rev)


def jump_seen(monthly: pd.DataFrame, rev: pd.DataFrame | None = None) -> np.ndarray:
    """True where a `real` verdict says the month was looked at for a jump:
    every month of a closed range, only the first month of an open one (the
    months after it had not happened when it was written - SPCX's 2026-09
    jump, under its open 2026-06 verdict, is still asked about)."""
    rev = reviews() if rev is None else rev
    real = rev[rev["verdict"] == "real"]
    seen = pd.concat([real[real["last"].notna()], real[real["last"].isna()].assign(last=lambda r: r["first"])])
    return judged(monthly, "real", seen)


def suspects(monthly: pd.DataFrame, month, rev: pd.DataFrame | None = None) -> pd.DataFrame:
    """The eligible $10B+ companies of `month` that a check flags and no
    verdict covers: `shares` (cap > 3x reported shares x price and turnover
    < 1%/day; silenced by a `real` verdict) or `jump` (cap up 1.5x more than
    the month's return - stock-paid mergers and first months after a listing
    trip it too; silenced where a `real` verdict looked at it, jump_seen).
    For a person to look at."""
    month = pd.Period(month, "M")
    rev = reviews() if rev is None else rev
    prev = monthly.loc[monthly["month"] == month - 1, ["sid", "mcap"]].rename(columns={"mcap": "prev_mcap"})
    m = monthly[monthly["month"] == month].merge(prev, on="sid", how="left")
    m = m[m["eligible"].fillna(False).astype(bool) & (m["mcap"] >= LARGE) & ~is_bad(m, rev)].copy()
    m["shares_x"] = m["mcap"] / (m["weightedAverageShsOut"] * m["price"]).where(lambda x: x > 0)
    m["turnover"] = m["dollar_volume"] / m["trading_days"] / m["mcap"]
    m["jump_x"] = m["mcap"] / m["prev_mcap"] / (1 + m["ret"].clip(lower=-0.99))
    shares = (m["shares_x"] > SHARES_X) & (m["turnover"] < SHARES_TURNOVER) & ~judged(m, "real", rev)
    jump = (m["jump_x"] > JUMP_X) & ~jump_seen(m, rev)
    m["why"] = np.select([shares & jump, shares, jump], ["shares+jump", "shares", "jump"], "")
    cols = ["sid", "ticker", "mcap", "price", "shares_x", "turnover", "jump_x", "why"]
    return m.loc[shares | jump, cols].sort_values("mcap", ascending=False).reset_index(drop=True)


def describe(s: pd.DataFrame, month) -> str:
    if s.empty:
        return f"caps check {pd.Period(month, 'M')}: nothing new to look at"
    rows = [f"  {r.ticker:<6} {r.sid}  ${r.mcap / 1e9:,.0f}B  shares x{r.shares_x:.1f}  "
            f"turnover {r.turnover:.2%}/day  jump x{r.jump_x:.2f}  ({r.why})" for r in s.itertuples()]
    return (f"caps check {pd.Period(month, 'M')}: {len(s)} $10B+ market caps to look at "
            f"(record a verdict in qf/data/cap_reviews.csv):\n" + "\n".join(rows))


ORDER = {"wrong": 0, "real": 1}      # how the file is laid out: wrong, then real; by first month, then ticker


def add(sid: str, ticker: str, first, last, verdict: str, reason: str, path: Path | str | None = None) -> str:
    """Write one verdict into the file as a person would: a quoted-if-needed
    CSV line, put among the lines it sorts with (ORDER), every other line and
    comment left as it was. `last` None or "" = still so in the newest month.
    Refuses a second range of the same company that overlaps one it has.
    Returns the line written."""
    path = REVIEWS if path is None else path
    if verdict not in ORDER:
        raise ValueError(f"verdict is 'wrong' or 'real', not {verdict!r}")
    first = pd.Period(first, "M")
    last = None if last in (None, "") else pd.Period(last, "M")
    if last is not None and last < first:
        raise ValueError(f"the range ends ({last}) before it starts ({first})")
    reason = " ".join(str(reason).split())
    if not reason:
        raise ValueError("a verdict needs its reason")
    far = pd.Period("2100-01", "M")
    for r in reviews(path).itertuples():
        if r.sid == sid and first <= (far if pd.isna(r.last) else r.last) and r.first <= (last or far):
            raise ValueError(f"{r.ticker} already has a {r.verdict} verdict for {r.first} -> "
                             f"{'' if pd.isna(r.last) else r.last} that overlaps; change that line by hand")
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerow([sid, ticker, str(first), "" if last is None else str(last),
                                                   verdict, reason])
    line = buf.getvalue()
    lines = Path(path).read_text().splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    key = (ORDER[verdict], str(first), ticker)
    header = next(i for i, x in enumerate(lines) if not x.startswith("#"))
    at = header + 1
    for i in range(header + 1, len(lines)):
        row = next(csv.reader([lines[i]]))
        if row and (ORDER.get(row[4], 9), row[2], row[1]) <= key:
            at = i + 1
    lines.insert(at, line)
    Path(path).write_text("".join(lines))
    return line
