"""Settle every suspect value without a person (Allen 2026-12-15): what Yahoo confirms or refutes is judged so, what
nobody can confirm is left out by default, and ql data review only lists those for a person who wants to look.

    sweep    once over the whole history (the first load, or the first update after this change), then each update
             only from the last day swept (jobs/swept.json)
    settle   a list of suspect items: the second opinion's answer, or wrong by "unjudged" (second_opinion.decide_all),
             recorded in reviews.csv like a person's verdicts. A split nobody can confirm sets its stock aside (kind
             stock, wrong): it is no longer tracked or in any stock pool
    commit   puts the verdicts into the data when no update follows (wrong_values, security_type other)

The update settles the items of its own checks the same way, so a suspect value never stops it (update.py).
A security that is delisted is not asked about: its symbol may belong to another company now.
"""
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from quantlab.data import calendar as cal
from quantlab.data import notes, quality, second_opinion
from quantlab.data.store import Store

SWEPT = "jobs/swept.json"            # {"through": day}: suspects up to this day have been settled
EPOCH = date(1900, 1, 1)


@dataclass(frozen=True)
class Settled:
    real: int = 0                    # items Yahoo confirmed
    wrong: int = 0                   # items Yahoo refuted
    unjudged: int = 0                # items nobody could confirm: left out
    set_aside: int = 0               # stocks set aside for a split nobody could confirm

    @property
    def total(self) -> int:
        return self.real + self.wrong + self.unjudged + self.set_aside

    def line(self) -> str:
        return (f"{self.total:,} suspect values settled: Yahoo confirmed {self.real:,} and refuted {self.wrong:,}; "
                f"{self.unjudged:,} nobody could confirm are left out"
                + (f", and {self.set_aside:,} stocks with a split nobody could confirm are set aside" if self.set_aside
                   else "")
                + (" (ql data review lists them)" if self.unjudged or self.set_aside else ""))


def items_between(store: Store, reviews, first: date | None, last: date) -> list[dict]:
    """The unjudged suspects from first to last: cap and price runs (quality.suspects) and splits that don't add up
    (quality.split_mismatches), as the checks list them."""
    items: list[dict] = []
    kinds = ("cap", "price") if store.has("market_cap") else ("price",)
    for kind in kinds:
        for r in quality.suspects(store, kind, reviews, first=first, last=last).itertuples():
            items.append({"kind": kind, "sid": int(r.sid), "symbol": quality._plain_symbol(r.symbol),
                          "day": f"{r.date:%Y-%m-%d}", "last": f"{r.last_date:%Y-%m-%d}", "days": int(r.days),
                          "value": float(r.value), "reason": r.reason})
    names = quality._current_symbols(store)
    for r in quality.split_mismatches(store, (first or EPOCH) - timedelta(days=1), last, reviews).itertuples():
        items.append({"kind": "split", "sid": int(r.sid), "symbol": quality._plain_symbol(names.get(int(r.sid))),
                      "day": f"{r.date:%Y-%m-%d}", "ratio": float(r.ratio), "close": float(r.close),
                      "prev_close": float(r.prev_close), "move": float(r.move)})
    return items


def settle(settings, store: Store, reviews, items: list[dict], log=None, busy: str = "leave out") -> tuple[object, list]:
    """Judge every item (second_opinion.decide_all) and record the verdicts. store: where our own closes are read.
    busy: what to do with the items Yahoo refused to answer (second_opinion.decide_all). Returns (reviews with the new
    verdicts, the decisions)."""
    gone = _delisted(store)
    asked = [{**i, "symbol": None} if int(i["sid"]) in gone else i for i in items]

    def closes_of(sid: int, day: date) -> float | None:
        x = store.sql("select close from prices_daily where sid = ? and date = ?", [sid, day])
        return float(x["close"].iloc[0]) if len(x) else None

    decided = second_opinion.decide_all(asked, closes_of, second_opinion.source(), log, busy)
    return record(settings, reviews, decided), decided


def record(settings, reviews, decided: list):
    """Keep the decisions like a person's verdicts (reviews.csv; in-memory verdicts in tests) and return the verdicts
    with them. A split nobody could confirm is recorded as its stock set aside."""
    rows = []
    for d in decided:
        if d.kind == "split" and d.by == second_opinion.UNJUDGED:
            rows.append(("stock", d.sid, [d.first], "wrong", d.by, f"{d.why} (split {d.first})"))
        else:
            days = [d.first] if d.kind == "split" else cal.sessions_between(d.first, d.last) or [d.first]
            rows.append((d.kind, d.sid, days, d.verdict, d.by, d.why))
    if isinstance(reviews, quality.FileReviews):
        quality.set_many(settings, rows)
        return quality.FileReviews(settings)
    for kind, sid, days, verdict, _, _ in rows:          # in-memory verdicts (tests)
        for day in days:
            reviews.set(kind, sid, day, verdict)
    return reviews


def count(decided: list) -> Settled:
    unjudged = [d for d in decided if d.by == second_opinion.UNJUDGED]
    return Settled(real=sum(1 for d in decided if d.by != second_opinion.UNJUDGED and d.verdict == "real"),
                   wrong=sum(1 for d in decided if d.by != second_opinion.UNJUDGED and d.verdict == "wrong"),
                   unjudged=sum(1 for d in unjudged if d.kind != "split"),
                   set_aside=len({d.sid for d in unjudged if d.kind == "split"}))


def sweep(settings, store: Store, reviews, log=print) -> tuple[object, Settled]:
    """Settle the suspects the data holds that were never swept: the whole history the first time, then from the day
    after the last sweep (jobs/swept.json) to the last day in the data. When Yahoo refuses some (too many requests),
    they get no verdict and the mark stays: the next sweep asks only those again. Returns (reviews, what was settled)."""
    last = _last_day(store)
    if last is None:
        return reviews, Settled()
    through = notes.read_json(settings, SWEPT, default={}).get("through")
    first = date.fromisoformat(through) + timedelta(days=1) if through else None
    if first is not None and first > last:
        return reviews, Settled()
    items = items_between(store, reviews, first, last)
    if items:
        log(f"Checking {len(items):,} suspect values {'in the whole history' if first is None else f'since {first}'} "
            f"with Yahoo ({len({i['symbol'] for i in items if i.get('symbol')}):,} symbols)")
        reviews, decided = settle(settings, store, reviews, items, log, busy="later")
        done = count(decided)
        log(done.line())
        if len(decided) < len(items):
            log(f"{len(items) - len(decided):,} suspect values not asked yet: the next update asks Yahoo again")
            return reviews, done
    else:
        done = Settled()
    notes.write_json(settings, SWEPT, {"through": str(last)})
    return reviews, done


def commit(store: Store, reviews, note: str = "Verdicts on suspect values") -> str:
    """Put the verdicts into the data when no update follows to do it: the values judged wrong (every DataPortal
    blanks them) and the stocks set aside (security_type other). Returns the data version."""
    txn = store.begin(note=note)
    try:
        wrong = quality.wrong_values(reviews)
        if len(wrong) or store.has("wrong_values"):
            txn.write("wrong_values", wrong)
        sec = txn.preview().read("securities")
        fix = sec[sec["sid"].isin(quality.not_stocks(reviews)) & (sec["security_type"] != "other")]
        if len(fix):
            txn.append("securities", fix.assign(security_type="other"))
        return txn.commit()
    except BaseException:
        txn.abort()
        raise


def _delisted(store: Store) -> set[int]:
    s = store.read("securities", ["sid", "last_date"])
    return set(s.loc[s["last_date"].notna(), "sid"].astype(int))


def _last_day(store: Store) -> date | None:
    if not store.has("prices_daily"):
        return None
    x = store.info("prices_daily").get("max_date")
    return date.fromisoformat(str(x)[:10]) if x else None


def unjudged(settings) -> pd.DataFrame:
    """The verdicts nobody confirmed (set_by unjudged): kind, sid, day, verdict, note."""
    t = quality.read_reviews(settings)
    return t[t["set_by"] == second_opinion.UNJUDGED].reset_index(drop=True)
