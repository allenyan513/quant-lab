"""What a person may want to look at after the data updates: `ql data review` (2026-12-14; optional since 2026-12-15).

Nothing waits for a person any more (quantlab/data/settle.py): every suspect value is judged by Yahoo or, when nobody
can confirm it, left out of the data by default. The queue lists what was left out that way, largest company first, so a
person can put back what is right:

    split   a stock set aside because a split didn't add up and nobody could confirm it: r lets the split in, w leaves
            it out; either way the stock is tracked again
    cap     a run of market caps left out (reviews.csv, set_by unjudged): r puts them back, w keeps them out
    price   a run of prices left out, the same way

Suspect values with no verdict at all (data never swept: an update since this change sweeps it) are listed too, and so
is what stopped an update without verdicts to keep. Notes (a new security, a symbol change inferred, ...) are listed only
with notes=True (ql data review --notes): they never stop anything.
A verdict goes to reviews.csv (quality.set_verdict_range) and the next update acts on it. Nothing here changes the data.
"""
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pandas as pd

from quantlab.data import calendar as cal
from quantlab.data import notes, quality, settle
from quantlab.data.blocked import blocked
from quantlab.data.store import Store

REVIEW_SESSIONS = 63                  # suspect values are looked for in this many recent trading days (about 3 months)
AROUND = 3                            # trading days of prices shown before and after an item

KINDS = ("split", "cap", "price", "note")
TITLE = {"split": "Split that doesn't add up", "cap": "Suspect market cap", "price": "Suspect price", "note": "Note"}
LEFT_OUT = {"split": "Stock set aside: a split nobody could confirm", "cap": "Market cap left out",
            "price": "Price left out"}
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
    left_out: bool = False            # left out by default (nobody could confirm it); a split: its stock is set aside

    @property
    def title(self) -> str:
        return LEFT_OUT[self.kind] if self.left_out else TITLE[self.kind]


def queue(settings, store: Store, since: date | None = None, with_notes: bool = False) -> list[Item]:
    """What a person may look at: what stopped the last update (splits first), what was left out by default (stocks set
    aside first, then the largest company first), suspect caps and prices with no verdict, then notes if with_notes.
    since: look for suspect values with no verdict from this day (default: the last REVIEW_SESSIONS trading days)."""
    reviews = quality.FileReviews(settings)
    gone = quality.not_stocks(reviews)
    items: list[Item] = [_stuck(i) for c in (blocked(settings) or {"checks": []})["checks"] for i in c["items"]
                         if i["verdict"] is None and i.get("kind") in ("split", "cap", "price") and i.get("sid") not in gone]
    items.sort(key=lambda i: i.kind != "split")
    items += left_out(settings, store)
    seen = {(i.kind, i.sid, i.first) for i in items}
    last = store.info("prices_daily").get("max_date") if store.has("prices_daily") else None
    if last is not None:
        last = date.fromisoformat(str(last)[:10])
        first = since or cal.sessions_between(last - timedelta(days=REVIEW_SESSIONS * 2), last)[-REVIEW_SESSIONS:][0]
        kinds = ("cap", "price") if store.has("market_cap") else ("price",)
        for kind in kinds:
            found = [_item(kind, r) for r in quality.suspects(store, kind, reviews, first=first, last=last).itertuples()]
            items += [i for i in found if (i.kind, i.sid, i.first) not in seen]
    if with_notes:
        items += note_items(settings, store)
    return items


def left_out(settings, store: Store) -> list[Item]:
    """The verdicts nobody confirmed (reviews.csv, set_by unjudged), one item per run of days: stocks set aside first,
    then the largest company first (its median market cap)."""
    t = settle.unjudged(settings)
    if t.empty:
        return []
    t = t[(t["kind"] != "stock") | (t["verdict"] == "wrong")]
    stocks = quality.FileReviews(settings).verdicts("stock")
    stocks = stocks.sort_values("date").drop_duplicates("sid", keep="last")
    put_back = set(stocks.loc[stocks["verdict"] == "real", "sid"].astype(int))
    names, size = _symbols(store), _size(store, set(t["sid"].astype(int)))
    out = []
    for (kind, sid, note), g in t.groupby(["kind", "sid", "note"], sort=False):
        if kind == "stock" and int(sid) in put_back:
            continue
        for a, b in _runs(sorted(date.fromisoformat(str(d)[:10]) for d in g["day"])):
            out.append(Item("split" if kind == "stock" else kind, int(sid), names.get(int(sid)), a, b, str(note),
                            left_out=True))
    out.sort(key=lambda i: (i.kind != "split", -size.get(i.sid, 0.0), i.first))
    return out


def note_items(settings, store: Store) -> list[Item]:
    """The open notes in jobs/issues.json."""
    names, out = _symbols(store), []
    for x in quality.open_issues(settings):
        detail = x.get("detail") or {}
        sid = x.get("sid")
        symbol = detail.get("symbol") or (names.get(int(sid)) if sid is not None else None)
        day = detail.get("day") or detail.get("date") or detail.get("last_date") or detail.get("fmp_date")
        when = date.fromisoformat(day) if isinstance(day, str) and len(day) == 10 else None
        out.append(Item("note", None if sid is None else int(sid), symbol, when, when, describe_note(x), int(x["id"])))
    return out


def counts(items: list[Item]) -> dict[str, int]:
    """How many of each: what `ql data update` prints when it is done. set_aside: stocks set aside for a split;
    left_out: runs of values left out; split, cap, price: items with no verdict yet; note: notes."""
    out = {k: sum(1 for i in items if i.kind == k and not i.left_out) for k in KINDS}
    out["set_aside"] = sum(1 for i in items if i.left_out and i.kind == "split")
    out["left_out"] = sum(1 for i in items if i.left_out and i.kind != "split")
    return out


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
    A stock set aside for its split comes back either way (the split in or out). Returns the number of days recorded."""
    if item.kind not in ("split", "cap", "price"):
        raise ValueError(f"a {item.kind} takes no verdict: close it with close_note")
    n = quality.set_verdict_range(settings, item.kind, item.sid, item.first, item.last, verdict, by, note)
    if item.kind == "split" and item.left_out:
        quality.set_verdicts(settings, "stock", item.sid, [item.first], "real", by, f"split judged {verdict}")
    return n


def not_a_stock(settings, item: Item, by: str, note: str = "") -> int:
    """The security is not a stock (a bond, a note, ...): from the next update it is no longer tracked, and none of its
    values are asked about again. Recorded as kind stock, verdict wrong, on the item's day."""
    if item.sid is None:
        raise ValueError("a note is not about one security")
    return quality.set_verdicts(settings, "stock", item.sid, [item.first or datetime.now(UTC).date()], "wrong", by, note)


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
    return Item(i["kind"], int(i["sid"]), i.get("symbol"), day, last, reason)


def _item(kind: str, r) -> Item:
    return Item(kind, int(r.sid), r.symbol if isinstance(r.symbol, str) else None, r.date.date(), r.last_date.date(),
                r.reason)


def _runs(days: list[date]) -> list[tuple[date, date]]:
    """Consecutive trading days as (first, last) runs."""
    out: list[tuple[date, date]] = []
    for d in days:
        if out and cal.next_session(out[-1][1]) >= d:
            out[-1] = (out[-1][0], d)
        else:
            out.append((d, d))
    return out


def _size(store: Store, sids: set[int]) -> dict[int, float]:
    """Each security's median market cap over its history: its usual size, which a wrong value hardly moves."""
    if not sids or not store.has("market_cap"):
        return {}
    x = store.sql(f"select sid, median(market_cap) as cap from market_cap where sid in ({','.join(map(str, sids))}) "
                  "group by sid")
    return dict(zip(x["sid"].astype(int), x["cap"].astype(float), strict=True))


def _symbols(store: Store) -> dict[int, str]:
    if not store.has("symbols"):
        return {}
    y = store.read("symbols", ["sid", "symbol_pub"], "end_date is null")
    return dict(zip(y["sid"].astype(int), y["symbol_pub"], strict=True))
