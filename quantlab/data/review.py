"""What a person may want to look at after the data updates: `ql data review` (2026-12-14; optional since 2026-12-15).

Nothing waits for a person (quantlab/data/settle.py): every suspect value the rules flag is left out by default. The
queue lists what was left out, by priority, so a person can put back what matters and is right:

    split   a split left out because it didn't move the price by the ratio: r writes it back (the next update fetches
            it again), w keeps it out
    cap     a run of market caps left out (reviews.csv, set_by unjudged): r puts them back, w keeps them out
    price   a run of prices left out, the same way
    dividend  a dividend at or above the close before its ex-date, left out (not paid, not in total returns): r puts
            it back, w keeps it out

Priority is the stock's median daily dollar volume (close x volume over its history): how much it matters to a backtest,
and unlike its market cap not moved by the share count that is often the suspect part. Everything is listed, high
priority first (PRIORITY), so a person can stop when the rest matters too little. What stopped an update without
verdicts to keep comes first; the open notes (a new security, a symbol change inferred, ...) last. The queue reads only
what the updates recorded: data never swept for suspects (swept is False: pulled before 2026-12-15 and not updated
since) has none recorded until its next update. A verdict goes to reviews.csv and the next update acts on it. Nothing
here changes the data (2026-12-18: one queue, no options to pick part of it).

For a program (an AI agent that looks things up for you, 2026-12-17):

    to_json(store, items)        the queue as JSON, each item with the prices around it and what each verdict means
                                 (ql data review --json)
    apply(settings, store, doc)  record a file of verdicts (ql data review --apply FILE): every entry is checked first and
                                 nothing is written if one is wrong; a "real" verdict, which puts values back, must name
                                 its source. See APPLY_FORMAT

Every write of a verdict or a note holds the pipeline lock (locked): the daily pipeline writes reviews.csv and
jobs/issues.json too, and each write rewrites the whole file, so without the lock one writer could undo the other.
"""
import math
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, timedelta

import pandas as pd

from quantlab.core.errors import QuantLabError
from quantlab.data import calendar as cal
from quantlab.data import lock, notes, quality, settle
from quantlab.data.blocked import blocked
from quantlab.data.store import Store

AROUND = 3                            # trading days of prices shown before and after an item

KINDS = ("split", "cap", "price", "dividend", "note")
JUDGED = ("split", "cap", "price", "dividend")      # the kinds that take a verdict (a note is closed)
TITLE = {"split": "Split that doesn't add up", "cap": "Suspect market cap", "price": "Suspect price",
         "dividend": "Suspect dividend", "note": "Note"}
LEFT_OUT = {"split": "Split left out: it doesn't add up", "cap": "Market cap left out",
            "price": "Price left out", "dividend": "Dividend left out"}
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
    kind: str                         # split | cap | price | dividend | note (a dividend: first = last = its ex-date)
    sid: int | None
    symbol: str | None
    first: date | None                # the day; a run of suspect days: its first day; a split: the split day
    last: date | None                 # the run's last day (= first for one day)
    reason: str
    note_id: int | None = None        # a note: its id in jobs/issues.json
    left_out: bool = False            # left out by default
    priority: str = ""                # what was left out: high, medium or low (PRIORITY)

    @property
    def title(self) -> str:
        return LEFT_OUT[self.kind] if self.left_out else TITLE[self.kind]


def queue(settings, store: Store) -> list[Item]:
    """What a person may look at, in order: what stopped the last update (splits first), what was left out by default
    (left_out: high priority first), then the open notes."""
    gone = quality.not_stocks(quality.FileReviews(settings))
    items: list[Item] = [_stuck(i) for c in (blocked(settings) or {"checks": []})["checks"] for i in c["items"]
                         if i["verdict"] is None and i.get("kind") in JUDGED and i.get("sid") not in gone]
    items.sort(key=lambda i: i.kind != "split")
    return items + left_out(settings, store) + note_items(settings, store)


def swept(settings) -> bool:
    """Whether the data was swept for suspect values (settle.sweep: the first load, or any update since 2026-12-15).
    Data never swept has none recorded, so the queue holds none of them yet."""
    return bool(notes.read_json(settings, settle.SWEPT, default={}).get("through"))


def left_out(settings, store: Store) -> list[Item]:
    """What was left out by default (reviews.csv, set_by unjudged), one item per run of days, by priority: the stock's
    median daily dollar volume, largest first; a split comes before values left out of the same stock."""
    t = settle.unjudged(settings)
    t = t[t["kind"].isin(JUDGED)]
    if t.empty:
        return []
    gone = quality.not_stocks(quality.FileReviews(settings))
    names, size = _symbols(store), _dollar_volume(store, set(t["sid"].astype(int)))
    out = []
    for (kind, sid, note), g in t.groupby(["kind", "sid", "note"], sort=False):
        if int(sid) in gone:
            continue
        days = sorted(date.fromisoformat(str(d)[:10]) for d in g["day"])
        for a, b in [(d, d) for d in days] if kind in settle.ONE_DAY else _runs(days):
            out.append(Item(kind, int(sid), names.get(int(sid)), a, b, str(note),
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
    """How many of each: what `ql data update` and `ql data review --list` print. splits_out: splits left out;
    left_out: runs of values left out; high, medium, low: what was left out at each priority; split, cap, price,
    dividend: what stopped an update, with no verdict yet (unjudged: their sum); note."""
    out = {k: sum(1 for i in items if i.kind == k and not i.left_out) for k in KINDS}
    out["unjudged"] = sum(out[k] for k in JUDGED)
    out["splits_out"] = sum(1 for i in items if i.left_out and i.kind == "split")
    out["left_out"] = sum(1 for i in items if i.left_out and i.kind != "split")
    for p in ("high", "medium", "low"):
        out[p] = sum(1 for i in items if i.left_out and i.priority == p)
    return out


def around(store: Store, item: Item, n: int = AROUND) -> pd.DataFrame:
    """The prices around an item, for a human to judge it: date, close (raw), market_cap (None without the table), ratio
    (a split that day, else None), dividend (one going ex that day, else None), flagged (the item's own days). Empty for
    a note without a security."""
    return around_many(store, [item], n)[0]


AROUND_COLUMNS = ["date", "close", "market_cap", "ratio", "dividend", "flagged"]
BATCH = 2000                          # items per query in around_many


def around_many(store: Store, items: list[Item], n: int = AROUND) -> list[pd.DataFrame]:
    """around() for many items, in the items' order, with one query per BATCH items in place of one per item (the whole
    queue for a program: minutes became seconds, 2026-12-22)."""
    out: list[pd.DataFrame] = [pd.DataFrame(columns=AROUND_COLUMNS) for _ in items]
    asked = [(k, i) for k, i in enumerate(items) if i.sid is not None and i.first is not None]
    cap = "c.market_cap" if store.has("market_cap") else "null"
    join = "left join market_cap c on c.sid = p.sid and c.date = p.date" if store.has("market_cap") else ""
    for at in range(0, len(asked), BATCH):
        part = asked[at:at + BATCH]
        pad = timedelta(days=4 * n + 10)
        windows = ", ".join(f"({k}, {int(i.sid)}, date '{i.first - pad}', date '{i.last + pad}')" for k, i in part)
        x = store.sql(f"""
            with w(k, sid, lo, hi) as (values {windows})
            select w.k, p.date, p.close, {cap} as market_cap, s.ratio, d.amount as dividend
            from w join prices_daily p on p.sid = w.sid and p.date between w.lo and w.hi
            {join}
            left join splits s on s.sid = p.sid and s.date = p.date
            left join dividends d on d.sid = p.sid and d.ex_date = p.date
            order by w.k, p.date""")
        x = x.drop_duplicates(["k", "date"])
        rows = {int(k): g for k, g in x.groupby("k", sort=False)}
        for k, i in part:
            g = rows.get(k)
            if g is None:
                continue
            first, last = pd.Timestamp(i.first), pd.Timestamp(i.last)
            inside = (g["date"] >= first) & (g["date"] <= last)
            keep = pd.concat([g[g["date"] < first].tail(n), g[inside], g[g["date"] > last].head(n)])
            out[k] = keep.assign(flagged=inside.loc[keep.index]).reset_index(drop=True)[AROUND_COLUMNS]
    return out


@contextmanager
def locked(settings) -> Iterator[None]:
    """Hold the pipeline lock while a verdict or a note is written (quantlab/data/lock.py: in cloud mode the lock object in
    the bucket). It is not waited for: while the daily pipeline runs, the write is refused with a QuantLabError."""
    with lock.held(settings) as got:
        if not got:
            raise QuantLabError("The daily pipeline (or another data update) is running, so verdicts can't be written now: "
                                "it writes reviews.csv and jobs/issues.json too",
                                fix="run the same command again when it has finished")
        yield


def judge(settings, item: Item, verdict: str, by: str, note: str = "") -> int:
    """Record a verdict on a split, cap or price item for every day it covers; the next data update acts on it (a split
    left out and judged real is fetched again and written back). Returns the number of days recorded."""
    if item.kind not in JUDGED:
        raise ValueError(f"a {item.kind} takes no verdict: close it with close_note")
    with locked(settings):
        if item.kind in settle.ONE_DAY:
            return quality.set_verdicts(settings, item.kind, item.sid, [item.first], verdict, by, note)
        return quality.set_verdict_range(settings, item.kind, item.sid, item.first, item.last, verdict, by, note)


def not_a_stock(settings, item: Item, by: str, note: str = "") -> int:
    """The security is not a stock (a bond, a note, ...): from the next update it is no longer tracked, and none of its
    values are asked about again. Recorded as kind stock, verdict wrong, on the item's day."""
    if item.sid is None:
        raise ValueError("a note is not about one security")
    with locked(settings):
        return quality.set_verdicts(settings, "stock", item.sid, [item.first or datetime.now(UTC).date()], "wrong", by,
                                    note)


def close_note(settings, note_id: int, by: str) -> bool:
    """Mark a note in jobs/issues.json as seen. False when there is no open note with that id."""
    with locked(settings):
        return _close(settings, [note_id], by) == 1


def _close(settings, ids: list[int], by: str) -> int:
    """Close the open notes with these ids in one write (the caller holds the lock). Returns how many were closed."""
    known, n = notes.read_json(settings, quality.ISSUES, default=[]), 0
    at = datetime.now(UTC).isoformat(timespec="seconds")
    for x in known:
        if x["id"] in ids and x["status"] == "open":
            x.update(status="closed", closed_by=by, closed_at=at)
            n += 1
    if n:
        notes.write_json(settings, quality.ISSUES, known)
    return n


def undo(settings, item: Item, verdict: str) -> int:
    """Take back a verdict a person just gave (the data node's page): the item is left out by default again, with the
    reason it had (item.reason), so it is back in the queue. verdict: what was given, "real", "wrong" or "not a stock"
    (that one only made the security not a stock: its values were never judged). Returns the number of days put back.
    Refused when the days are not judged by a person: there is nothing to take back."""
    with locked(settings):
        if verdict == "not a stock":
            return quality.remove_verdicts(settings, "stock", item.sid, [item.first])
        if item.kind not in JUDGED:
            raise ValueError(f"a {item.kind} takes no verdict")
        days = [item.first] if item.kind in settle.ONE_DAY else cal.sessions_between(item.first, item.last) or [item.first]
        t = quality.read_reviews(settings)
        mine = t[(t["kind"] == item.kind) & (t["sid"] == int(item.sid)) & t["day"].isin([str(d) for d in days])]
        if len(mine) != len(days) or (mine["set_by"] == settle.UNJUDGED).any():
            raise QuantLabError(f"{item.symbol or item.sid} has no verdict of yours on these days to take back")
        return quality.set_many(settings, [(item.kind, item.sid, days, "wrong", settle.UNJUDGED, item.reason)])


def judged_since(settings, since: str | None) -> int:
    """How many verdicts people have given that no update has acted on yet: runs of days judged after `since` (the time
    the data's version was made, ISO), one per kind, security and time of judging."""
    t = quality.read_reviews(settings)
    t = t[t["set_by"] != settle.UNJUDGED]
    if since:
        t = t[pd.to_datetime(t["set_at"], utc=True) >= pd.Timestamp(since).tz_convert("UTC").floor("s")]     # set_at is to the second
    return len(t.drop_duplicates(["kind", "sid", "set_at"]))


# -- For a program: the queue as JSON, and a file of verdicts --

MEANING = {   # what each verdict does, given with every item of to_json (the interactive command has its own wording)
    "split": {"real": "the split happened: it is fetched again and written back at the next update",
              "wrong": "the split did not happen: it stays out and prices adjust as if it never did"},
    "cap": {"real": "the market cap is right: it is put back from the next update",
            "wrong": "the market cap is wrong: every read leaves it out"},
    "price": {"real": "the price is right: it is put back from the next update",
              "wrong": "the price is wrong: every read leaves it out"},
    "dividend": {"real": "the dividend was paid, this amount on this ex-date: it is put back from the next update",
                 "wrong": "the amount is wrong: it is not paid and not in total returns"},
}
APPLY_FORMAT = {
    "by": "who judged, e.g. agent:claude (left out: your git user name)",
    "verdicts": [{"kind": "cap | price | dividend | split | stock", "symbol": "the item's symbol (or sid: its number)",
                  "from": "YYYY-MM-DD, the item's from", "to": "YYYY-MM-DD, the item's to (left out: = from)",
                  "verdict": "real | wrong (kind stock, wrong: it is not a stock at all, stop tracking it)",
                  "source": "where it was confirmed (a URL, a filing): required for real",
                  "note": "why, in a sentence"}],
    "close_notes": ["note_id of a note that was looked at"],
}

RULES = (
    ("Leave out what you can't confirm: an item with no verdict stays left out of the data, which is the safe default"),
    ("real puts values back into every backtest: give it only with a source that confirms it"),
)


def to_json(store: Store, items: list[Item]) -> dict:
    """The queue for a program: every item with its id, the prices around it (around) and what each verdict means, and
    how to answer (APPLY_FORMAT, the command). Plain JSON types only; a missing number is null."""
    out, prices = [], around_many(store, items)
    for n, i in enumerate(items, 1):
        row = {"id": n, "kind": i.kind, "title": i.title, "symbol": i.symbol, "sid": i.sid,
               "from": i.first and str(i.first), "to": i.last and str(i.last), "reason": i.reason,
               "left_out": i.left_out, "priority": i.priority or None}
        if i.kind == "note":
            row["note_id"] = i.note_id
        else:
            row["meaning"] = MEANING[i.kind]
            row["prices"] = [{"date": str(r.date)[:10], "close": _num(r.close), "market_cap": _num(r.market_cap),
                              "split_ratio": _num(r.ratio), "dividend": _num(r.dividend), "flagged": bool(r.flagged)}
                             for r in prices[n - 1].itertuples(index=False)]
        out.append(row)
    return {"data_version": store.version, "items": out,
            "answer": {"command": "uv run ql data review --apply <file.json>", "format": APPLY_FORMAT,
                       "rules": list(RULES)}}


def _num(x) -> float | None:
    if x is None:
        return None
    x = float(x)
    return None if math.isnan(x) else x


@dataclass(frozen=True)
class Applied:
    verdicts: int                     # entries recorded
    days: int                         # trading days they cover
    notes_closed: int


def apply(settings, store: Store, doc: dict, by: str | None = None) -> Applied:
    """Record a file of verdicts (APPLY_FORMAT) in one write of reviews.csv, holding the pipeline lock. Every entry is checked
    first; if one is wrong a QuantLabError lists every problem and nothing is written. by: who judged (default the file's
    "by")."""
    if not isinstance(doc, dict):
        raise QuantLabError("The verdicts file must be a JSON object with \"verdicts\" (and \"close_notes\")",
                            fix="ql data review --json shows the format under answer.format")
    by = by or doc.get("by")
    entries, ids = doc.get("verdicts") or [], doc.get("close_notes") or []
    problems = [] if by else ["say who judged: \"by\" in the file (or set git config --global user.name)"]
    if not isinstance(entries, list) or not isinstance(ids, list):
        problems.append("\"verdicts\" and \"close_notes\" must be lists")
        entries, ids = [], []
    symbols = [e["symbol"] for e in entries if isinstance(e, dict) and isinstance(e.get("symbol"), str)]
    sids = quality.sids_of(store, symbols) if symbols else {}
    rows = []
    for n, e in enumerate(entries, 1):
        row, why = _entry(e, sids)
        if why:
            problems.append(f"verdicts[{n}]: {why}")
        else:
            rows.append((*row, by))
    open_ids = {int(x["id"]) for x in quality.open_issues(settings)}
    problems += [f"close_notes: no open note with id {i}" for i in ids if not isinstance(i, int) or i not in open_ids]
    if problems:
        raise QuantLabError("Nothing was recorded: " + "; ".join(problems),
                            fix="fix the file and run it again (the format: ql data review --json, answer.format)")
    if not rows and not ids:
        return Applied(0, 0, 0)
    with locked(settings):
        days = quality.set_many(settings, [(k, sid, d, v, who, note) for k, sid, d, v, note, who in rows])
        closed = _close(settings, ids, by) if ids else 0
    return Applied(len(rows), days, closed)


def _entry(e, sids: dict[str, int]) -> tuple[tuple | None, str]:
    """One entry of a verdicts file -> ((kind, sid, days, verdict, note), "") or (None, what is wrong with it)."""
    if not isinstance(e, dict):
        return None, "each entry is an object"
    kind, verdict = e.get("kind"), e.get("verdict")
    if kind not in (*JUDGED, "stock"):
        return None, f"kind must be cap, price, dividend, split or stock, not {kind!r}"
    if verdict not in ("real", "wrong"):
        return None, f"verdict must be real or wrong, not {verdict!r}"
    source, note = str(e.get("source") or "").strip(), str(e.get("note") or "").strip()
    if verdict == "real" and not source:
        return None, "a real verdict puts values back: give its source"
    if isinstance(e.get("sid"), int):
        sid = e["sid"]
    elif isinstance(e.get("symbol"), str) and e["symbol"] in sids:
        sid = sids[e["symbol"]]
    else:
        return None, f"symbol {e.get('symbol')!r} not found (or give sid)" if e.get("symbol") else "give symbol or sid"
    try:
        first = date.fromisoformat(e["from"]) if e.get("from") else None
        last = date.fromisoformat(e["to"]) if e.get("to") else first
    except (TypeError, ValueError):
        return None, "from and to are dates, YYYY-MM-DD"
    if first is None and kind != "stock":
        return None, "give from (the item's first day)"
    if first is not None and last < first:
        return None, "to is before from"
    if kind in settle.ONE_DAY and last != first:
        return None, f"a {kind} has one day: from (to left out)"
    if kind == "stock":
        days = [first or datetime.now(UTC).date()]
    elif kind == "dividend":                       # its ex-date, as the data has it
        days = [first]
    else:
        days = cal.sessions_between(first, last)
        if not days:
            return None, f"no trading day from {first} to {last}"
    text = f"{note} (source: {source})" if note and source else (note or (f"source: {source}" if source else ""))
    return (kind, int(sid), days, verdict, text), ""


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
