"""Daily prices that jump and come straight back: almost always a bad print.

MSGK 2026-10-26 (the first daily update): 388.63 -> 164.03 -> 305.42, -58%
then +86%. FMP's series had one wrong close. The update's -90% / +300% limits
(P7) do not catch a move like that, and a short-term strategy would buy it
as "the biggest faller". Real moves that size exist too (a failed drug
trial, a takeover, a reverse split FMP adjusted late), so - as with market
caps (caps.py) - nothing is dropped by a rule:

  suspects()        a day whose return is at least SPIKE in size, followed by
                    a day that takes back at least RECOVER of it (in log
                    terms), with no verdict yet: printed by every
                    `qf data update` and by `python -m qf data check-prices`.
                    Given the monthly panel, only companies of MIN_MCAP or
                    more at the month end before: below that, jumps that come
                    back are mostly real (pennies, rights, warrants) - from
                    2025-10 to 2026-10, 471 suspects, 6 of them $1B+
  price_reviews.csv a person's verdict for each one looked at (in git):
                    `wrong` = that day's close is a bad print: Data(universe=
                    "qf") blanks its close and the returns into and out of it
                    (the move between the days around it is unknown, not
                    zero); `real` = it happened, stop flagging it
  is_bad()          the rows a `wrong` verdict blanks
  add()             write one verdict the way a person would (the web's
                    data quality page uses it); you review `git diff`

The IBKR loop (qf/live/daily.py) refuses to send an order in a company with
an unreviewed suspect in its recent sessions.
"""

from __future__ import annotations

import csv
import io
from pathlib import Path

import numpy as np
import pandas as pd

REVIEWS = Path(__file__).with_name("price_reviews.csv")
SPIKE = 0.4             # |return| of the first day
RECOVER = 0.5           # the next day takes back at least half of it (log returns)
MIN_MCAP = 1e9          # with a monthly panel: the market cap at the month end before
LOOK_BACK = 30          # days: what `check-prices` and the data quality page show by default


def reviews(path: Path | str | None = None) -> pd.DataFrame:
    """sid, ticker, date (the first day of the spike), verdict, reason."""
    path = REVIEWS if path is None else path
    r = pd.read_csv(path, comment="#", dtype=str, keep_default_na=False)
    bad = set(r["verdict"]) - {"wrong", "real"}
    if bad:
        raise ValueError(f"{path}: verdict is 'wrong' or 'real', not {sorted(bad)}")
    r["date"] = pd.to_datetime(r["date"])
    return r


def suspects(prices: pd.DataFrame, since=None, rev: pd.DataFrame | None = None,
             monthly: pd.DataFrame | None = None, min_mcap: float = MIN_MCAP) -> pd.DataFrame:
    """Spikes whose first day is on or after `since` and that have no verdict:
    sid, ticker, date, ret, next_ret, adj_close (of that day), before (the
    close the session before), after (the close the session after). monthly:
    keep only companies whose market cap at the month end before the spike
    was at least min_mcap."""
    rev = reviews() if rev is None else rev
    p = prices[["sid", "date", "ticker", "adj_close", "ret"]]
    if since is not None:
        p = p[p["date"] >= pd.Timestamp(since) - pd.Timedelta(days=14)]     # room for the day before
    p = p.sort_values(["sid", "date"])
    g = p.groupby("sid", sort=False)
    nxt, before, after = g["ret"].shift(-1), g["adj_close"].shift(1), g["adj_close"].shift(-1)
    a, b = np.log1p(p["ret"]), np.log1p(nxt)
    hit = ((p["ret"].abs() >= SPIKE) & (np.sign(a) == -np.sign(b)) & (b.abs() >= RECOVER * a.abs())).fillna(False)
    out = p[hit].assign(next_ret=nxt[hit], before=before[hit], after=after[hit])
    if since is not None:
        out = out[out["date"] >= pd.Timestamp(since)]
    seen = set(zip(rev["sid"], rev["date"]))
    out = out[np.array([(s, d) not in seen for s, d in zip(out["sid"], out["date"])], dtype=bool)]
    if monthly is not None:
        cap = monthly.set_index(["sid", "month"])["mcap"]
        before_month = out["date"].dt.to_period("M") - 1
        size = cap.reindex(list(zip(out["sid"], before_month))).to_numpy()
        out = out[np.nan_to_num(size, nan=0.0) >= min_mcap]
    return out[["sid", "ticker", "date", "ret", "next_ret", "adj_close", "before", "after"]].reset_index(drop=True)


def is_bad(prices: pd.DataFrame, rev: pd.DataFrame | None = None) -> tuple[np.ndarray, np.ndarray]:
    """(close, ret) masks: True where a `wrong` verdict blanks the close (that
    day) and the return (that day and the next session of that company)."""
    rev = reviews() if rev is None else rev
    rev = rev[rev["verdict"] == "wrong"]
    close = np.zeros(len(prices), dtype=bool)
    ret = np.zeros(len(prices), dtype=bool)
    if rev.empty:
        return close, ret
    sid, date = prices["sid"].to_numpy(), prices["date"].to_numpy()
    for r in rev.itertuples():
        mine = np.flatnonzero(sid == r.sid)
        if not len(mine):
            continue
        days = date[mine]
        at = mine[days == np.datetime64(r.date)]
        close[at] = ret[at] = True
        later = mine[days > np.datetime64(r.date)]
        if len(later):
            ret[later[np.argmin(date[later])]] = True
    return close, ret


def clean(prices: pd.DataFrame, rev: pd.DataFrame | None = None) -> pd.DataFrame:
    """prices with the `wrong` verdicts' closes and returns blanked."""
    close, ret = is_bad(prices, rev)
    if not (close.any() or ret.any()):
        return prices
    out = prices.copy()
    out.loc[close, "adj_close"] = np.nan
    out.loc[ret, "ret"] = np.nan
    return out


ORDER = {"wrong": 0, "real": 1}      # how the file is laid out: wrong, then real; by date, then ticker


def add(sid: str, ticker: str, date, verdict: str, reason: str, path: Path | str | None = None) -> str:
    """Write one verdict into the file as a person would: a quoted-if-needed
    CSV line, put among the lines it sorts with (ORDER), every other line and
    comment left as it was. Refuses a second verdict for the same company and
    day. Returns the line written. (caps.add is the model.)"""
    path = REVIEWS if path is None else path
    if verdict not in ORDER:
        raise ValueError(f"verdict is 'wrong' or 'real', not {verdict!r}")
    day = f"{pd.Timestamp(date):%Y-%m-%d}"
    reason = " ".join(str(reason).split())
    if not reason:
        raise ValueError("a verdict needs its reason")
    for r in reviews(path).itertuples():
        if r.sid == sid and f"{r.date:%Y-%m-%d}" == day:
            raise ValueError(f"{r.ticker} already has a {r.verdict} verdict for {day}; change that line by hand")
    buf = io.StringIO()
    csv.writer(buf, lineterminator="\n").writerow([sid, ticker, day, verdict, reason])
    line = buf.getvalue()
    lines = Path(path).read_text().splitlines(keepends=True)
    if lines and not lines[-1].endswith("\n"):
        lines[-1] += "\n"
    key = (ORDER[verdict], day, ticker)
    header = next(i for i, x in enumerate(lines) if not x.startswith("#"))
    at = header + 1
    for i in range(header + 1, len(lines)):
        row = next(csv.reader([lines[i]]))
        if row and (ORDER.get(row[3], 9), row[2], row[1]) <= key:
            at = i + 1
    lines.insert(at, line)
    Path(path).write_text("".join(lines))
    return line


def describe(s: pd.DataFrame, since=None, min_mcap: float | None = MIN_MCAP) -> str:
    when = f" since {pd.Timestamp(since):%Y-%m-%d}" if since is not None else ""
    when += f", ${min_mcap / 1e9:,.0f}B+" if min_mcap else ""
    if s.empty:
        return f"price check{when}: nothing new to look at"
    rows = [f"  {r.ticker:<6} {r.sid}  {r.date:%Y-%m-%d}  {r.before:,.2f} -> {r.adj_close:,.2f} "
            f"({r.ret:+.0%}), next day {r.next_ret:+.0%}" for r in s.itertuples()]
    return (f"price check{when}: {len(s)} prices that jump and come back "
            f"(record a verdict in qf/data/price_reviews.csv):\n" + "\n".join(rows))
