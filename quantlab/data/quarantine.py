"""Quarantine: a stock whose data fails a per-stock check is left out of every DataPortal read; the update carries on.

Since 2026-12-01. Before, one bad split (JAGX, RMTX on 2026-11-24) stopped the whole daily update, so no strategy
wrote results until a human judged it. Now:

    check names the stock  ->  the stock goes on the list (the `quarantine` table, part of the data version)
                           ->  DataPortal leaves it out: features, universe, strategies and backtests never see it
    each later update      ->  refetch its splits and prices near the problem day, check it again
                               fixed, or a human judged the split "real"  ->  off the list
    too many new at once   ->  looks systematic (FMP broken): stop the update as before

Only checks with CheckResult.isolate = True can quarantine (today: splits.consistent). Checks about the whole data set
(calendar, SPY's price, coverage, duplicate keys...) still stop the update.
The list lives in the data version, not beside it: only the daily update writes it (one copy of the data, written only by
production code), and a backtest on one data version always sees the same stocks.
"""
from __future__ import annotations

from datetime import date, timedelta

import pandas as pd

from quantlab.data.schemas import TABLES

from .quality import CheckResult, split_mismatches
from .store import Store

MAX_NEW = 20                   # more stocks than this quarantined in one update: systematic, stop the update instead
RECHECK_DAYS = 10              # the recheck looks at the stock's splits from this many days before its problem day
REFETCH_DAYS = 30              # the refetch replaces splits and prices from this many days before the problem day


def current(store: Store) -> pd.DataFrame:
    """The list in this store: sid, since (day it went on the list), day (the problem day), check_name, detail."""
    if not store.has("quarantine"):
        return TABLES["quarantine"].empty()
    return store.read("quarantine", where="true order by sid")


def window_start(listed: pd.DataFrame) -> date | None:
    """First day the refetch replaces, for all listed stocks together; None if the list is empty."""
    if listed.empty:
        return None
    return pd.Timestamp(listed["day"].min()).date() - timedelta(days=REFETCH_DAYS)


def replace_splits(have: pd.DataFrame, fetched: pd.DataFrame, sids, start: date) -> pd.DataFrame:
    """The splits table with these stocks' rows from start on replaced by what was refetched. Pure function.
    Older rows stay: a split an earlier update moved to the day the price really jumped (update.settle_splits) is not
    undone by FMP's history."""
    sids = {int(x) for x in sids}
    at = pd.Timestamp(start)
    keep = ~(have["sid"].isin(sids) & (pd.to_datetime(have["date"]) >= at))
    new = fetched[fetched["sid"].isin(sids) & (pd.to_datetime(fetched["date"]) >= at)]
    return pd.concat([have[keep], new], ignore_index=True).drop_duplicates(["sid", "date"], keep="last")


def settle(store: Store, listed: pd.DataFrame, checks: list[CheckResult], day: date,
           reviews=None) -> tuple[pd.DataFrame, list[dict], CheckResult | None]:
    """The list after this update -> (new list, issues for data_issues, a block-level check if too many are new).
    store: the staged data (after the refetch). listed: the list before this update. Pure apart from reading store.
    - Still on the list: a listed stock whose splits from RECHECK_DAYS before its problem day still mismatch.
    - Added: stocks named by a failed isolate check (a stock already listed keeps its since and reason).
    - Released: listed stocks that pass now (refetch fixed them, or a human judged the split real)."""
    keep = []
    if not listed.empty:
        first = pd.Timestamp(listed["day"].min()).date() - timedelta(days=RECHECK_DAYS)
        bad = split_mismatches(store, first, day, sids=listed["sid"].tolist(), reviews=reviews)
        for r in listed.itertuples(index=False):
            near = bad[(bad["sid"] == r.sid) & (bad["date"] > pd.Timestamp(r.day) - timedelta(days=RECHECK_DAYS))]
            if len(near):
                keep.append(r._asdict())
    held = {int(r["sid"]) for r in keep}
    added = []
    for c in checks:
        if not (c.isolate and not c.ok):
            continue
        for item in c.items:
            sid = int(item["sid"])
            if sid in held or sid in {a["sid"] for a in added}:
                continue
            added.append({"sid": sid, "since": pd.Timestamp(day), "day": pd.Timestamp(item["day"]),
                          "check_name": c.name, "detail": _describe(item)})
    out = pd.DataFrame(keep + added, columns=list(TABLES["quarantine"].columns))
    out = out.astype({"sid": "int32"}).sort_values("sid").reset_index(drop=True)
    gone = sorted(set(listed["sid"].astype(int)) - set(out["sid"].astype(int)))
    issues = [{"kind": "quarantined", "sid": a["sid"], "detail": {"check": a["check_name"], "day": str(a["day"].date()),
                                                                  "reason": a["detail"]}} for a in added]
    issues += [{"kind": "quarantine_released", "sid": int(s), "detail": {"day": str(day)}} for s in gone]
    stop = None
    if len(added) > MAX_NEW:
        stop = CheckResult("quarantine.size", "block", False,
                           f"{len(added)} stocks would be quarantined in one update (at most {MAX_NEW}): that looks "
                           f"systematic (FMP or the update itself), so the update stops. First ones: "
                           + ", ".join(f"sid {a['sid']} ({a['check_name']} {a['day']:%Y-%m-%d})" for a in added[:8]))
    return out, issues, stop


def _describe(item: dict) -> str:
    if item.get("kind") == "split":
        return (f"split {item['ratio']:g} on {item['day']}: close {item['close']:,.4g}, day before "
                f"{item['prev_close']:,.4g}, {item['move']:.2f}x after the ratio")
    return ", ".join(f"{k} {v}" for k, v in item.items() if k not in ("sid", "symbol"))


def listing(store: Store, reviews=None) -> list[dict]:
    """The list as the console shows it, newest problem first: sid, symbol (current ticker), day, since, sessions (trading
    days on the list up to the data's last day), check_name, detail, ratio (the split's, for a split check), verdict
    (the human's verdict on that split: "real", "wrong" or None)."""
    listed = current(store)
    if listed.empty:
        return []
    sids = [int(x) for x in listed["sid"]]
    names = store.sql("""
        select sid, symbol_pub from (
            select sid, symbol_pub, row_number() over (partition by sid order by start_date desc) as rn
            from symbols where sid in (select unnest(?::integer[]))
        ) where rn = 1""", [sids]).set_index("sid")["symbol_pub"]
    ratios = store.sql("select sid, date, ratio from splits where sid in (select unnest(?::integer[]))", [sids])
    days = [d for d in store.read("calendar", ["date"])["date"]]
    seen = {} if reviews is None else {(int(r.sid), r.date): r.verdict for r in reviews.verdicts("split").itertuples()}
    out = []
    for r in listed.sort_values(["day", "sid"], ascending=[False, True]).itertuples(index=False):
        ratio = ratios[(ratios["sid"] == r.sid) & (ratios["date"] == r.day)]["ratio"]
        out.append({"sid": int(r.sid), "symbol": names.get(int(r.sid)), "day": r.day.date(), "since": r.since.date(),
                    "sessions": sum(1 for d in days if d >= r.since), "check_name": r.check_name, "detail": r.detail,
                    "ratio": float(ratio.iloc[0]) if len(ratio) else None,
                    "verdict": seen.get((int(r.sid), pd.Timestamp(r.day)))})
    return out


SUSPECT_COLUMNS = ["sid", "symbol", "date", "value", "reason", "last_date", "days"]


def unjudged_splits(store: Store, reviews=None) -> pd.DataFrame:
    """The split review queue (`ql admin data suspects --kind split`, /api/data/suspects?kind=split): stocks quarantined by
    the split check whose split has no verdict yet, in the suspects' columns (date = last_date = the split day, value =
    the ratio, reason = why it went on the list, days = 1), newest first.
    Built from the quarantine list, so a stock stays in the queue as long as it is quarantined (#369: the old list read
    only the latest split check, which looks back 10 days, so a stock dropped off it while still quarantined).
    reviews None: judged ones are listed too."""
    rows = [x for x in listing(store, reviews) if x["check_name"] == "splits.consistent" and x["verdict"] is None]
    out = pd.DataFrame([{"sid": x["sid"], "symbol": x["symbol"], "date": pd.Timestamp(x["day"]), "value": x["ratio"],
                         "reason": x["detail"], "last_date": pd.Timestamp(x["day"]), "days": 1} for x in rows],
                       columns=SUSPECT_COLUMNS)
    return out.astype({"sid": "int64", "days": "int64", "value": float})
