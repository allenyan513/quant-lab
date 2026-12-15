"""What needs a human after a data update, in one queue: `ql data review` (2026-12-14).

Four kinds of item, in this order:

    split      a split that didn't move the price by the ratio                   } stop the update until judged
    cap        a run of market caps that jumped without the price               } (block-level checks, quality.py)
    cap_stock  a stock whose market cap is out of line with reported shares     }
               x close: judged once per stock, asked again if the gap moves    }
    price      a run of suspect prices nobody has judged                        }
    note    an open issue an update recorded in jobs/issues.json: a new security, an inferred symbol change, a split
            announced but not yet in the price... (never stops anything)

When an update stopped, its items come from the check it recorded (jobs/checks/, quantlab/data/blocked.py): that day is
not in the data yet. Suspect values already in the data are found again here too (--since for further back).
A verdict (real or wrong) goes to reviews.csv (quality.set_verdict_range) and the next update acts on it: a cap or price
judged wrong is left out of every read, a split judged wrong is left out of the data. A note is closed in
jobs/issues.json. Nothing here changes the data or the rules that find suspects: those only find; a person decides
(2026-10-26).
"""
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pandas as pd

from quantlab.data import calendar as cal
from quantlab.data import notes, quality
from quantlab.data.blocked import blocked
from quantlab.data.store import Store

REVIEW_SESSIONS = 63                  # suspect values are looked for in this many recent trading days (about 3 months)
AROUND = 3                            # trading days of prices shown before and after an item

KINDS = ("split", "cap", "cap_stock", "price", "note")
JUDGED = ("split", "cap", "cap_stock", "price")       # the kinds that take a verdict
TITLE = {"split": "Split that doesn't add up", "cap": "Market cap jump", "cap_stock": "Market cap out of line with shares",
         "price": "Suspect price", "note": "Note"}
NOTE_TITLE = {
    "new_security": "New security",
    "symbol_change_inferred": "Symbol change inferred",
    "too_many_new": "Too many new securities in one update",
    "delisted": "Delisted",
    "price_gap": "No price for a while",
    "split_pending": "Split announced, the price hasn't moved yet",
    "split_redated": "Split moved to the day the price moved",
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
    level: float | None = None        # cap_stock: cap / (shares x close), kept with the verdict


def queue(settings, store: Store, since: date | None = None) -> list[Item]:
    """Everything waiting for a person: what stopped the last update (splits first), then suspect caps and prices in
    the data (largest company first), then notes.
    since: look for suspect values in the data from this day (default: the last REVIEW_SESSIONS trading days)."""
    reviews = quality.FileReviews(settings)
    items: list[Item] = [_stuck(i) for c in (blocked(settings) or {"checks": []})["checks"] for i in c["items"]
                         if i["verdict"] is None and i.get("kind") in JUDGED]
    items.sort(key=lambda i: i.kind != "split")
    runs = {(i.kind, i.sid, i.first) for i in items}
    stocks = {(i.kind, i.sid) for i in items if i.kind == "cap_stock"}
    last = store.info("prices_daily").get("max_date") if store.has("prices_daily") else None
    if last is not None:
        last = date.fromisoformat(str(last)[:10])
        first = since or cal.sessions_between(last - timedelta(days=REVIEW_SESSIONS * 2), last)[-REVIEW_SESSIONS:][0]
        caps = quality.flags(store, "cap", first=first, last=last) if store.has("market_cap") else None
        for kind in (("cap", "cap_stock", "price") if caps is not None else ("price",)):
            found = [_item(kind, r) for r in quality.suspects(store, kind, reviews, first=first, last=last,
                                                               flagged=caps if kind != "price" else None).itertuples()]
            items += [i for i in found if ((i.kind, i.sid) not in stocks if i.kind == "cap_stock"
                                           else (i.kind, i.sid, i.first) not in runs)]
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
    if item.kind == "cap_stock":                       # a state over many days: show the latest ones
        item = Item(item.kind, item.sid, item.symbol, item.last, item.last, item.reason)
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
    if item.kind not in JUDGED:
        raise ValueError(f"a {item.kind} takes no verdict: close it with close_note")
    if item.kind == "cap_stock":                       # once for the stock, at the level it was judged
        return quality.set_verdicts(settings, "cap_stock", item.sid, [item.first], verdict, by, note, level=item.level)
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


def _stuck(i: dict) -> Item:
    """An item of the check that stopped the update (quality.py writes them; blocked() adds the verdict)."""
    day = date.fromisoformat(i["day"])
    last = date.fromisoformat(i["last"]) if i.get("last") else day
    if i["kind"] == "split":
        reason = (f"split {i['ratio']:g} on {i['day']}: close {i['close']:,.4g}, day before {i['prev_close']:,.4g}, "
                  f"{i['move']:.2f}x after the ratio (it should be about 1x)")
    else:
        reason = i.get("reason", "")
    return Item(i["kind"], int(i["sid"]), i.get("symbol"), day, last, reason, level=i.get("level"))


def _item(kind: str, r) -> Item:
    level = float(r.level) if kind == "cap_stock" else None
    return Item(kind, int(r.sid), r.symbol if isinstance(r.symbol, str) else None, r.date.date(), r.last_date.date(),
                r.reason, level=level)


def _symbols(store: Store) -> dict[int, str]:
    if not store.has("symbols"):
        return {}
    y = store.read("symbols", ["sid", "symbol_pub"], "end_date is null")
    return dict(zip(y["sid"].astype(int), y["symbol_pub"], strict=True))
