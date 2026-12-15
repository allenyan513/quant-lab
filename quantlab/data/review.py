"""What a person may want to look at after the data updates: `ql data review` (2026-12-14; optional since 2026-12-15).

Nothing waits for a person (quantlab/data/settle.py): every suspect value the rules flag is left out by default. The
queue lists what was left out, by priority, so a person can put back what matters and is right:

    split   a stock set aside because a split didn't move the price by the ratio: r lets the split in, w leaves it
            out; either way the stock is tracked again
    cap     a run of market caps left out (reviews.csv, set_by unjudged): r puts them back, w keeps them out
    price   a run of prices left out, the same way

Priority is the stock's median daily dollar volume (close x volume over its history): how much it matters to a backtest,
and unlike its market cap not moved by the share count that is often the suspect part. By default only the high
priority ones are listed (PRIORITY); all=True lists every one. Suspect values with no verdict at all (data never swept:
an update since 2026-12-15 sweeps it) and what stopped an update without verdicts to keep are listed too. Notes (a new
security, a symbol change inferred, ...) only with notes=True. A verdict goes to reviews.csv and the next update acts on
it. Nothing here changes the data.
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
LEFT_OUT = {"split": "Stock set aside: a split that doesn't add up", "cap": "Market cap left out",
            "price": "Price left out"}
PRIORITY = ((100e6, "high"), (20e6, "medium"))   # median daily dollar volume at least this; below: low
MAX_DOLLAR_VOLUME = 1e11                          # no US stock trades $100B a day: a day above it is a broken volume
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
    left_out: bool = False            # left out by default; a split: its stock is set aside
    priority: str = ""                # what was left out: high, medium or low (PRIORITY)

    @property
    def title(self) -> str:
        return LEFT_OUT[self.kind] if self.left_out else TITLE[self.kind]


def queue(settings, store: Store, since: date | None = None, with_notes: bool = False,
          everything: bool = False) -> list[Item]:
    """What a person may look at: what stopped the last update (splits first), what was left out by default (high
    priority only, unless everything), suspect caps and prices with no verdict, then notes if with_notes.
    since: look for suspect values with no verdict from this day (default: the last REVIEW_SESSIONS trading days)."""
    reviews = quality.FileReviews(settings)
    gone = quality.not_stocks(reviews)
    items: list[Item] = [_stuck(i) for c in (blocked(settings) or {"checks": []})["checks"] for i in c["items"]
                         if i["verdict"] is None and i.get("kind") in ("split", "cap", "price") and i.get("sid") not in gone]
    items.sort(key=lambda i: i.kind != "split")
    items += [i for i in left_out(settings, store) if everything or i.priority == "high"]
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
    """What was left out by default (reviews.csv, set_by unjudged), one item per run of days, by priority: the stock's
    median daily dollar volume, largest first; a stock set aside comes before values left out of the same stock."""
    t = settle.unjudged(settings)
    if t.empty:
        return []
    t = t[(t["kind"] != "stock") | (t["verdict"] == "wrong")]
    stocks = quality.FileReviews(settings).verdicts("stock")
    stocks = stocks.sort_values("date").drop_duplicates("sid", keep="last")
    put_back = set(stocks.loc[stocks["verdict"] == "real", "sid"].astype(int))
    names, size = _symbols(store), _dollar_volume(store, set(t["sid"].astype(int)))
    out = []
    for (kind, sid, note), g in t.groupby(["kind", "sid", "note"], sort=False):
        if kind == "stock" and int(sid) in put_back:
            continue
        for a, b in _runs(sorted(date.fromisoformat(str(d)[:10]) for d in g["day"])):
            out.append(Item("split" if kind == "stock" else kind, int(sid), names.get(int(sid)), a, b, str(note),
                            left_out=True, priority=priority(size.get(int(sid), 0.0))))
    out.sort(key=lambda i: (-size.get(i.sid, 0.0), i.kind != "split", i.first))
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
    out["high"] = sum(1 for i in items if i.left_out and i.priority == "high")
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


def priority(dollar_volume: float) -> str:
    return next((name for line, name in PRIORITY if dollar_volume >= line), "low")


def _dollar_volume(store: Store, sids: set[int]) -> dict[int, float]:
    """Each security's median daily dollar volume (close x volume) over its history, leaving out days over
    MAX_DOLLAR_VOLUME: FMP's volume is sometimes broken by reverse splits (WHLR shows trillions of shares a day)."""
    if not sids:
        return {}
    x = store.sql(f"""
        select sid, median(case when close * volume <= {MAX_DOLLAR_VOLUME} then close * volume end) as dv
        from prices_daily where sid in ({','.join(map(str, sids))}) group by sid""")
    return dict(zip(x["sid"].astype(int), x["dv"].fillna(0.0).astype(float), strict=True))


def _symbols(store: Store) -> dict[int, str]:
    if not store.has("symbols"):
        return {}
    y = store.read("symbols", ["sid", "symbol_pub"], "end_date is null")
    return dict(zip(y["sid"].astype(int), y["symbol_pub"], strict=True))
