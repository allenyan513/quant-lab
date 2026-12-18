"""Suspect values are left out by default (Allen 2026-12-15): what the rules in quantlab/data/quality.py flag in FMP's
data (a suspect market cap, price or dividend, a split the price didn't follow) is marked unconfirmed and left out of
every read. No other source is asked and nothing waits for a person; ql data review is optional and lists them by
priority (quantlab/data/review.py), for a person who wants to put back what is right.

    sweep    once over the whole history (the first load, or the first update after this change), then each update
             only from the last day swept (jobs/swept.json); a check added later (dividends, 2026-12-18) sweeps its own
             whole history once, marked in the same file
    settle   a list of suspect items: each recorded in reviews.csv as wrong, set_by "unjudged". A split that doesn't add
             up is the split record left out, not the stock (Allen 2026-12-15): the price didn't move, so the record is
             most likely what's wrong (WY's 2010 special dividend recorded as a 2-for-1); setting the stock aside
             would have dropped 71 listed stocks, Globe Life among them
    commit   puts the verdicts into the data when no update follows (wrong_values, the splits left out)

The update settles the items of its own checks the same way, so a suspect value never stops it (update.py).
A person's verdict always wins: one already judged is not flagged again, and a later verdict replaces "unjudged".
Yahoo Finance was asked as a second opinion from 2026-12-14 to 12-15; it rate-limited and timed out too often to rely on.
"""
from dataclasses import dataclass
from datetime import date, timedelta

import pandas as pd

from quantlab.data import calendar as cal
from quantlab.data import notes, quality
from quantlab.data.store import Store

UNJUDGED = "unjudged"                # set_by of what was left out by default
CHECKS = {"caps.suspects", "prices.suspects", "dividends.suspects", "splits.consistent"}   # settled item by item
SWEPT = "jobs/swept.json"            # {"through": day, "dividends": true}: suspects up to this day have been settled
ONE_DAY = ("split", "dividend")      # kinds whose item is one day, never a run (a dividend's day is its ex-date)
EPOCH = date(1900, 1, 1)


@dataclass(frozen=True)
class Decision:
    kind: str                        # cap, price, dividend or split
    sid: int
    symbol: str | None
    first: date                      # the day; a run of days: its first day
    last: date
    why: str


@dataclass(frozen=True)
class Settled:
    left_out: int = 0                # runs of caps and prices, and dividends, left out
    splits: int = 0                  # splits left out: they don't add up

    @property
    def total(self) -> int:
        return self.left_out + self.splits

    def line(self) -> str:
        parts = [f"{self.left_out:,} run{'s' * (self.left_out != 1)} of suspect values left out" if self.left_out else "",
                 f"{self.splits:,} split{'s' * (self.splits != 1)} that don't add up left out" if self.splits else ""]
        return ", ".join(p for p in parts if p) + " (optional: ql data review)"


def items_between(store: Store, reviews, first: date | None, last: date,
                  kinds: tuple[str, ...] = ("cap", "price", "dividend", "split")) -> list[dict]:
    """The unjudged suspects from first to last: cap and price runs and dividends (quality.suspects) and splits that
    don't add up (quality.split_mismatches), as the checks list them. kinds: only these."""
    items: list[dict] = []
    values = [k for k in ("cap", "price", "dividend") if k in kinds
              and store.has({"cap": "market_cap", "price": "prices_daily", "dividend": "dividends"}[k])]
    for kind in values:
        for r in quality.suspects(store, kind, reviews, first=first, last=last).itertuples():
            items.append({"kind": kind, "sid": int(r.sid), "symbol": quality._plain_symbol(r.symbol),
                          "day": f"{r.date:%Y-%m-%d}", "last": f"{r.last_date:%Y-%m-%d}", "days": int(r.days),
                          "value": float(r.value), "reason": r.reason})
    if "split" not in kinds:
        return items
    names = quality._current_symbols(store)
    for r in quality.split_mismatches(store, (first or EPOCH) - timedelta(days=1), last, reviews).itertuples():
        items.append({"kind": "split", "sid": int(r.sid), "symbol": quality._plain_symbol(names.get(int(r.sid))),
                      "day": f"{r.date:%Y-%m-%d}", "ratio": float(r.ratio), "close": float(r.close),
                      "prev_close": float(r.prev_close), "move": float(r.move)})
    return items


def decide(items: list[dict]) -> list[Decision]:
    """Every item left out: a cap or price run, or a split record."""
    out = []
    for i in items:
        first = date.fromisoformat(i["day"])
        last = date.fromisoformat(i.get("last") or i["day"])
        why = (f"split {i['ratio']:g} on {i['day']}: the price moved {i['move']:.2f}x after the ratio (should be 1x)"
               if i["kind"] == "split" else i.get("reason") or "suspect")
        out.append(Decision(i["kind"], int(i["sid"]), i.get("symbol"), first, last, why))
    return out


def settle(settings, reviews, items: list[dict]) -> tuple[object, list[Decision]]:
    """Leave every item out (decide) and record it. Returns (reviews with the new verdicts, the decisions)."""
    decided = decide(items)
    return record(settings, reviews, decided), decided


def record(settings, reviews, decided: list[Decision]):
    """Keep the decisions as verdicts by "unjudged" (reviews.csv; in-memory verdicts in tests) and return the verdicts
    with them. A split on its day, a cap or price run on each of its days."""
    rows = []
    for d in decided:
        days = [d.first] if d.kind in ONE_DAY else cal.sessions_between(d.first, d.last) or [d.first]
        rows.append((d.kind, d.sid, days, "wrong", UNJUDGED, d.why))
    if isinstance(reviews, quality.FileReviews):
        quality.set_many(settings, rows)
        return quality.FileReviews(settings)
    for kind, sid, days, verdict, _, _ in rows:          # in-memory verdicts (tests)
        for day in days:
            reviews.set(kind, sid, day, verdict)
    return reviews


def count(decided: list[Decision]) -> Settled:
    return Settled(left_out=sum(1 for d in decided if d.kind != "split"),
                   splits=sum(1 for d in decided if d.kind == "split"))


def sweep(settings, store: Store, reviews, log=print) -> tuple[object, Settled]:
    """Settle the suspects the data holds that were never swept: the whole history the first time, then from the day
    after the last sweep (jobs/swept.json) to the last day in the data. Data swept before the dividend check existed
    has its dividends swept over the whole history once. Returns (reviews, what was settled)."""
    last = _last_day(store)
    if last is None:
        return reviews, Settled()
    state = notes.read_json(settings, SWEPT, default={})
    through = state.get("through")
    first = date.fromisoformat(through) + timedelta(days=1) if through else None
    items = items_between(store, reviews, first, last) if first is None or first <= last else []
    if first is not None and not state.get("dividends"):        # swept before 2026-12-18: the dividends' history once
        items += items_between(store, reviews, None, first - timedelta(days=1), kinds=("dividend",))
    done = Settled()
    if items:
        reviews, decided = settle(settings, reviews, items)
        done = count(decided)
        log(f"{'In the whole history' if first is None else f'Since {first}'}: {done.line()}")
    if first is None or first <= last or not state.get("dividends"):
        notes.write_json(settings, SWEPT, {"through": str(last) if first is None or first <= last else through,
                                           "dividends": True})
    return reviews, done


def commit(store: Store, reviews, note: str = "Suspect values left out") -> str:
    """Put the verdicts into the data when no update follows to do it: the values judged wrong (every DataPortal
    blanks them), the splits judged wrong (left out of the splits table) and the securities marked not a stock
    (security_type other). Returns the data version."""
    txn = store.begin(note=note)
    try:
        wrong = quality.wrong_values(reviews)
        if len(wrong) or store.has("wrong_values"):
            txn.write("wrong_values", wrong)
        splits = txn.preview().read("splits")
        kept = without_wrong_splits(splits, reviews)
        if len(kept) < len(splits):
            txn.write("splits", kept)
        sec = txn.preview().read("securities")
        fix = sec[sec["sid"].isin(quality.not_stocks(reviews)) & (sec["security_type"] != "other")]
        if len(fix):
            txn.append("securities", fix.assign(security_type="other"))
        return txn.commit()
    except BaseException:
        txn.abort()
        raise


def without_wrong_splits(splits: pd.DataFrame, reviews) -> pd.DataFrame:
    """The splits table without the splits judged wrong: prices are then adjusted as if they never happened."""
    wrong = reviews.verdicts("split")
    wrong = wrong[wrong["verdict"] == "wrong"]
    if wrong.empty or splits.empty:
        return splits
    gone = pd.MultiIndex.from_frame(splits[["sid", "date"]].astype({"sid": "int64"})).isin(
        pd.MultiIndex.from_frame(wrong[["sid", "date"]].assign(sid=wrong["sid"].astype("int64"),
                                                               date=pd.to_datetime(wrong["date"]))))
    return splits[~gone]


def _last_day(store: Store) -> date | None:
    if not store.has("prices_daily"):
        return None
    x = store.info("prices_daily").get("max_date")
    return date.fromisoformat(str(x)[:10]) if x else None


def unjudged(settings) -> pd.DataFrame:
    """The verdicts nobody has looked at (set_by unjudged): kind, sid, day, verdict, note."""
    t = quality.read_reviews(settings)
    return t[t["set_by"] == UNJUDGED].reset_index(drop=True)
