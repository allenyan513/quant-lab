"""What needs a human after a data update, in one queue: `ql data review` (2026-12-14).

Four kinds of item, in this order:

    split   a stock quarantined because its split didn't move the price by the ratio (quarantine.unjudged_splits)
    cap     a run of suspect market caps nobody has judged (quality.suspects)
    price   a run of suspect prices nobody has judged
    note    an open issue an update recorded in jobs/issues.json: a new security, an inferred symbol change, a split
            announced but not yet in the price...

A verdict on a split, cap or price (real or wrong) goes to reviews.csv (quality.set_verdict_range), and the next data
update acts on it: a value judged wrong is left out of every read, a split judged real lets its stock out of quarantine.
A note is closed in jobs/issues.json. Nothing here changes the data or the rules that find suspects: those are in
quality.py and quarantine.py, and they only find; a human decides (2026-10-26).
"""
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pandas as pd

from quantlab.data import calendar as cal
from quantlab.data import notes, quality, quarantine
from quantlab.data.store import Store

REVIEW_SESSIONS = 63                  # suspect values are looked for in this many recent trading days (about 3 months)
AROUND = 3                            # trading days of prices shown before and after an item

KINDS = ("split", "cap", "price", "note")
TITLE = {"split": "Split that doesn't add up", "cap": "Suspect market cap", "price": "Suspect price", "note": "Note"}
NOTE_TITLE = {
    "new_security": "New security",
    "symbol_change_inferred": "Symbol change inferred",
    "too_many_new": "Too many new securities in one update",
    "delisted": "Delisted",
    "price_gap": "No price for a while",
    "split_pending": "Split announced, the price hasn't moved yet",
    "split_redated": "Split moved to the day the price moved",
    "quarantined": "Quarantined",
    "quarantine_released": "Out of quarantine",
    "fx_missing": "No FX rate",
    "ff_fetch_failed": "Fama-French download failed",
    "ff_revised": "Fama-French data revised",
}


@dataclass(frozen=True)
class Item:
    kind: str                         # split | cap | price | note
    sid: int | None
    symbol: str | None
    first: date | None                # the day; a run of suspect days: its first day; a split: the split day
    last: date | None                 # the run's last day (= first for one day)
    reason: str
    note_id: int | None = None        # a note: its id in jobs/issues.json


def queue(settings, store: Store, since: date | None = None) -> list[Item]:
    """Everything waiting for a human, splits first, then suspect caps and prices (largest company first), then notes.
    since: look for suspect values from this day (default: the last REVIEW_SESSIONS trading days of the data)."""
    reviews = quality.FileReviews(settings)
    items: list[Item] = []
    if store.has("quarantine"):
        items += [_item("split", r) for r in quarantine.unjudged_splits(store, reviews).itertuples()]
    last = store.info("prices_daily").get("max_date") if store.has("prices_daily") else None
    if last is not None:
        last = date.fromisoformat(str(last)[:10])
        first = since or cal.sessions_between(last - timedelta(days=REVIEW_SESSIONS * 2), last)[-REVIEW_SESSIONS:][0]
        kinds = ("cap", "price") if store.has("market_cap") else ("price",)
        for kind in kinds:
            items += [_item(kind, r) for r in quality.suspects(store, kind, reviews, first=first, last=last).itertuples()]
    names = _symbols(store)
    for x in quality.open_issues(settings):
        detail = x.get("detail") or {}
        sid = x.get("sid")
        symbol = detail.get("symbol") or (names.get(int(sid)) if sid is not None else None)
        day = detail.get("day") or detail.get("date") or detail.get("last_date") or detail.get("fmp_date")
        when = date.fromisoformat(day) if isinstance(day, str) and len(day) == 10 else None
        items.append(Item("note", None if sid is None else int(sid), symbol, when, when, describe_note(x), int(x["id"])))
    return items


def counts(items: list[Item]) -> dict[str, int]:
    """How many of each kind: what `ql data update` prints when it is done."""
    return {k: sum(1 for i in items if i.kind == k) for k in KINDS}


def around(store: Store, item: Item, n: int = AROUND) -> pd.DataFrame:
    """The prices around an item, for a human to judge it: date, close (raw), market_cap (None without the table), ratio
    (a split that day, else None), flagged (the item's own days). Empty for a note without a security."""
    cols = ["date", "close", "market_cap", "ratio", "flagged"]
    if item.sid is None or item.first is None:
        return pd.DataFrame(columns=cols)
    lo, hi = item.first - timedelta(days=4 * n + 10), item.last + timedelta(days=4 * n + 10)
    cap = ("(select market_cap from market_cap c where c.sid = p.sid and c.date = p.date)"
           if store.has("market_cap") else "null")
    x = store.sql(f"""
        select p.date, p.close, {cap} as market_cap,
               (select ratio from splits s where s.sid = p.sid and s.date = p.date) as ratio
        from prices_daily p
        where p.sid = ? and p.date between cast(? as date) and cast(? as date)
        order by p.date""", [int(item.sid), str(lo), str(hi)])
    if x.empty:
        return pd.DataFrame(columns=cols)
    first, last = pd.Timestamp(item.first), pd.Timestamp(item.last)
    inside = (x["date"] >= first) & (x["date"] <= last)
    keep = pd.concat([x[x["date"] < first].tail(n), x[inside], x[x["date"] > last].head(n)])
    return keep.assign(flagged=inside.loc[keep.index]).reset_index(drop=True)[cols]


def judge(settings, item: Item, verdict: str, by: str, note: str = "") -> int:
    """Record a verdict on a split, cap or price item for every day it covers; the next data update acts on it.
    Returns the number of days recorded."""
    if item.kind not in ("split", "cap", "price"):
        raise ValueError(f"a {item.kind} takes no verdict: close it with close_note")
    return quality.set_verdict_range(settings, item.kind, item.sid, item.first, item.last, verdict, by, note)


def close_note(settings, note_id: int, by: str) -> bool:
    """Mark a note in jobs/issues.json as seen. False when there is no open note with that id."""
    known = notes.read_json(settings, quality.ISSUES, default=[])
    for x in known:
        if x["id"] == note_id and x["status"] == "open":
            x.update(status="closed", closed_by=by, closed_at=datetime.now(UTC).isoformat(timespec="seconds"))
            notes.write_json(settings, quality.ISSUES, known)
            return True
    return False


def describe_note(x: dict) -> str:
    """One line for an issue: what it is, then its details (the symbol is shown apart)."""
    title = NOTE_TITLE.get(x["kind"], x["kind"].replace("_", " ").capitalize())
    rest = ", ".join(f"{k.replace('_', ' ')} {v}" for k, v in (x.get("detail") or {}).items() if k != "symbol")
    return f"{title}: {rest}" if rest else title


def _item(kind: str, r) -> Item:
    return Item(kind, int(r.sid), r.symbol if isinstance(r.symbol, str) else None, r.date.date(), r.last_date.date(),
                r.reason)


def _symbols(store: Store) -> dict[int, str]:
    if not store.has("symbols"):
        return {}
    y = store.read("symbols", ["sid", "symbol_pub"], "end_date is null")
    return dict(zip(y["sid"].astype(int), y["symbol_pub"], strict=True))
