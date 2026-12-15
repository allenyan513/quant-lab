"""A second opinion on every suspect value (2026-12-15): suspect market caps, suspect prices and splits that don't add up
are checked against Yahoo Finance, and what nobody can confirm is left out of the data by default.

    kind    Yahoo agrees                                       Yahoo disagrees                      Yahoo can't tell
    cap     cap within CAP_OFF of Yahoo's shares x close       off by CAP_OFF or more: wrong        wrong, by "unjudged"
    price   close within PRICE_OFF of Yahoo's close            further off: wrong                   wrong, by "unjudged"
    split   the same split within SPLIT_DAYS days              no such split: wrong                 the stock is set aside

Most suspect caps are FMP's share count gone wrong (small companies shown at $100B+), which Yahoo shows plainly. Yahoo's
shares are every share class (impliedSharesOutstanding), as FMP's cap counts them; for a past day, Yahoo's share count
history as of that day, scaled by today's ratio of all classes to the class it tracks (SHARE_HISTORY_DAYS). With every
class counted, multi-class companies agree within 1.2x, so the line is 1.5x.

What Yahoo can't tell (it doesn't know the symbol, has no share count near the day, or fails) is judged wrong by
"unjudged": left out of every read like a wrong value, and listed by ql data review for a person who wants to look.
A split nobody can confirm sets its stock aside (kind stock, wrong): whichever way the split went, a wrong guess puts a
fake jump into its prices. The verdicts go to reviews.csv like a person's, by "yahoo" or "unjudged"; a person can change
any of them. Nothing waits for a person (Allen 2026-12-15: 99% of the data is right; the update must not stop for the
rest).

Yahoo's interface is unofficial: when it fails, its items are "unjudged" (left out), never let through. Too many
requests (or no connection) is no answer at all: everyone pauses (PAUSES) and asks again; what it still refuses the
sweep asks at the next update (decide_all busy="later"). Tests never reach Yahoo: tests/conftest.py replaces source()
with a fake.
"""
from __future__ import annotations

import logging
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal, Protocol

import pandas as pd

log = logging.getLogger(__name__)

BY = "yahoo"                 # set_by of its verdicts in reviews.csv
UNJUDGED = "unjudged"        # set_by of what nobody could confirm: left out by default, listed by ql data review
WORKERS = 2                  # symbols asked at once (4 hit Yahoo's rate limit after about 1,200 requests)
PAUSES = (30, 60, 120)       # seconds every worker waits when Yahoo says too many requests, then the symbol again
SHARE_HISTORY_DAYS = 120     # a past day uses Yahoo's share count history only with a point this close to the day
CAP_OFF = 1.5                # FMP's market cap this many times off Yahoo's shares x close (either way): wrong
PRICE_OFF = 0.05             # a close more than 5% off Yahoo's: wrong
SPLIT_DAYS = 3               # Yahoo's split may be dated up to this many calendar days off ours
SPLIT_RATIO_OFF = 0.01       # ... and its ratio off by 1% at most
CHECKS = {"caps.suspects", "prices.suspects", "splits.consistent"}   # the block checks it can settle

Verdict = Literal["real", "wrong"]


class Source(Protocol):
    """What the second opinion needs from a data source. Each method returns None when it doesn't know; a symbol with no
    shares counts as unknown (Yahoo answers an unknown symbol's splits with an empty list)."""

    def shares(self, symbol: str) -> float | None:
        """Shares outstanding now."""

    def splits(self, symbol: str) -> pd.Series | None:
        """Every split: index date, value ratio (new shares per old: 4.0 for 4-for-1, 0.1 for 1-for-10)."""

    def closes(self, symbol: str, first: date, last: date) -> pd.Series | None:
        """Daily closes adjusted for later splits (not for dividends): index date."""

    def share_history(self, symbol: str) -> pd.Series | None:
        """Share counts as of past days, as reported then (not adjusted for later splits): index date. May track one
        class only; settle scales it to shares()."""


class Busy(Exception):
    """Yahoo is limiting requests (too many) or can't be reached: not an answer, ask again later."""


def _limited(e: Exception) -> bool:
    name = type(e).__name__
    return (isinstance(e, ConnectionError | TimeoutError) or name == "YFRateLimitError" or "Connection" in name
            or "Timeout" in name or "Too Many Requests" in str(e))


class Yahoo:
    """Yahoo Finance through yfinance. Any error is logged and answered with None."""

    def _ticker(self, symbol: str):
        import yfinance  # lazy: loads yfinance and its HTTP client
        return yfinance.Ticker(symbol.replace(".", "-"))      # BRK.A at Yahoo is BRK-A

    def shares(self, symbol: str) -> float | None:
        """Every share class (impliedSharesOutstanding); the traded class when Yahoo has no implied count."""
        try:
            info = self._ticker(symbol).info
        except Exception as e:  # noqa: BLE001  (unofficial interface: any failure means "don't know")
            if _limited(e):
                raise Busy(str(e)) from e
            log.warning("Yahoo shares for %s: %s", symbol, e)
            return None
        n = info.get("impliedSharesOutstanding") or info.get("sharesOutstanding")
        return float(n) if n else None

    def share_history(self, symbol: str) -> pd.Series | None:
        try:
            s = self._ticker(symbol).get_shares_full(start="2000-01-01")
        except Exception as e:  # noqa: BLE001  (as above)
            if _limited(e):
                raise Busy(str(e)) from e
            log.warning("Yahoo share history for %s: %s", symbol, e)
            return None
        if s is None or len(s) == 0:
            return None
        s = _naive(s)
        return s[~s.index.duplicated(keep="last")].sort_index()

    def splits(self, symbol: str) -> pd.Series | None:
        try:
            s = self._ticker(symbol).splits
        except Exception as e:  # noqa: BLE001  (as above)
            if _limited(e):
                raise Busy(str(e)) from e
            log.warning("Yahoo splits for %s: %s", symbol, e)
            return None
        return _naive(s)

    def closes(self, symbol: str, first: date, last: date) -> pd.Series | None:
        try:
            h = self._ticker(symbol).history(start=first, end=last + timedelta(days=1), auto_adjust=False)
        except Exception as e:  # noqa: BLE001  (as above)
            if _limited(e):
                raise Busy(str(e)) from e
            log.warning("Yahoo prices for %s: %s", symbol, e)
            return None
        return _naive(h["Close"]) if len(h) else None


def _naive(s: pd.Series) -> pd.Series:
    s = s.copy()
    s.index = pd.to_datetime(s.index).tz_localize(None).normalize()
    return s.astype(float)


def source() -> Source:
    """The source the update asks (tests replace this function)."""
    return Yahoo()


@dataclass(frozen=True)
class Decision:
    kind: str                # cap, price or split
    sid: int
    symbol: str | None
    first: date              # the day judged; a run of days is judged on its first day
    last: date
    verdict: Verdict
    why: str
    by: str = BY             # yahoo, or unjudged when nobody could confirm it


def settle(checks, closes_of, src: Source) -> list[Decision]:
    """Ask src about every item of the failed CHECKS. closes_of(sid, day) gives our own raw close (for the cap check).
    Returns one Decision per item src could answer; decide_all also covers the rest."""
    return answer([i for c in checks if not c.ok and c.name in CHECKS for i in c.items], closes_of, src)[0]


def decide_all(items: list[dict], closes_of, src: Source, log=None, busy: str = "leave out") -> list[Decision]:
    """One Decision for every item: Yahoo's answer, or wrong by UNJUDGED (left out until a person looks).
    busy: what to do with the items of symbols Yahoo refused to answer (too many requests, even after PAUSES):
    "leave out" like the rest, or "later": no Decision, so they are asked again next time."""
    got, unasked = answer(items, closes_of, src, log)
    done = {(d.kind, d.sid, d.first) for d in got}
    for item in items:
        first = date.fromisoformat(item["day"])
        if (item["kind"], int(item["sid"]), first) in done or (busy == "later" and item.get("symbol") in unasked):
            continue
        last = date.fromisoformat(item.get("last") or item["day"])
        why = ("a split nobody could confirm: the stock is set aside" if item["kind"] == "split"
               else "Yahoo didn't answer (too many requests): left out" if item.get("symbol") in unasked
               else "nobody could confirm it: left out")
        got.append(Decision(item["kind"], int(item["sid"]), item.get("symbol"), first, last, "wrong", why, UNJUDGED))
    return got


class _Pause:
    """Shared by the workers: when Yahoo says too many requests, everyone waits; after the last pause, everyone stops."""

    def __init__(self):
        self.lock, self.until, self.stopped = threading.Lock(), 0.0, False

    def wait(self) -> None:
        while (left := self.until - time.monotonic()) > 0:
            time.sleep(min(left, 1.0))

    def hold(self, seconds: float) -> None:
        with self.lock:
            self.until = max(self.until, time.monotonic() + seconds)


def answer(items: list[dict], closes_of, src: Source, log=None) -> tuple[list[Decision], set[str]]:
    """Yahoo's answers to the items it can judge (cap, price or split dicts: kind, sid, symbol, day, last, value or
    ratio). One set of questions per symbol, WORKERS symbols at a time. Returns (decisions, the symbols Yahoo refused
    to answer for too many requests, even after PAUSES)."""
    by_symbol: dict[str, list[dict]] = {}
    for item in items:
        if item.get("symbol") and item.get("kind") in ("cap", "price", "split"):
            by_symbol.setdefault(item["symbol"], []).append(item)
    pause = _Pause()

    def ask(symbol: str, mine: list[dict]) -> list[Decision]:
        shares = src.shares(symbol)                       # a symbol Yahoo has no shares for is one it doesn't know
        splits = src.splits(symbol) if shares else None
        if not shares or splits is None:
            return []
        history = src.share_history(symbol) if any(i["kind"] == "cap" for i in mine) else None
        prices = [date.fromisoformat(i["day"]) for i in mine if i["kind"] == "price"]
        closes = src.closes(symbol, min(prices), max(prices)) if prices else None
        return [d for i in mine if (d := _judge(i, symbol, shares, splits, history, closes, closes_of)) is not None]

    def one(pair: tuple[str, list[dict]]) -> list[Decision] | None:
        for wait in (*PAUSES, None):
            pause.wait()
            if pause.stopped:
                return None
            try:
                return ask(*pair)
            except Busy:
                if wait is None:
                    pause.stopped = True
                    return None
                if log is not None and pause.until <= time.monotonic():
                    log(f"  Yahoo: too many requests, waiting {wait} s")
                pause.hold(wait)
        return None

    out: list[Decision] = []
    unasked: set[str] = set()
    pairs = sorted(by_symbol.items())
    with ThreadPoolExecutor(WORKERS) as pool:
        for n, (pair, got) in enumerate(zip(pairs, pool.map(one, pairs), strict=True), 1):
            if got is None:
                unasked.add(pair[0])
            else:
                out += got
            if log is not None and n % 100 == 0:
                log(f"  Yahoo: {n:,} of {len(pairs):,} symbols")
    if unasked and log is not None:
        log(f"  Yahoo kept refusing (too many requests): {len(unasked):,} symbols not asked")
    return out, unasked


def _judge(item: dict, symbol: str, shares: float, splits: pd.Series, history: pd.Series | None,
           closes: pd.Series | None, closes_of) -> Decision | None:
    kind, sid = item["kind"], int(item["sid"])
    first = date.fromisoformat(item["day"])
    last = date.fromisoformat(item.get("last") or item["day"])

    def decide(verdict: Verdict, why: str) -> Decision:
        return Decision(kind, sid, symbol, first, last, verdict, why)

    if kind == "split":
        return decide(*split_verdict(splits, first, float(item["ratio"])))
    later = _later(splits, first)          # Yahoo's numbers are adjusted for the splits after the day
    if kind == "cap":
        close = closes_of(sid, first)
        if not close:
            return None
        then = shares_on(first, shares, splits, history)
        if then is None:
            return None
        return decide(*cap_verdict(float(item["value"]), then * close))
    if kind == "price":
        mine = closes_of(sid, first)
        if closes is None or not mine or pd.Timestamp(first) not in closes.index:
            return None
        return decide(*price_verdict(mine, float(closes.loc[pd.Timestamp(first)]) * later))
    return None


def shares_on(day: date, now: float, splits: pd.Series, history: pd.Series | None) -> float | None:
    """Every class's shares on day, on that day's basis. Recent days (no history point after day, or within
    SHARE_HISTORY_DAYS of today's count): today's count taken back through the splits since. Older days: the history's
    count nearest the day, carried through the splits in between, scaled by today's ratio of all classes to the class
    the history tracks. None: no history near an old day."""
    t = pd.Timestamp(day)
    if history is None or history.empty or history.index.max() <= t:
        return now / _later(splits, day)
    near = history[(history.index >= t - pd.Timedelta(days=SHARE_HISTORY_DAYS))
                   & (history.index <= t + pd.Timedelta(days=SHARE_HISTORY_DAYS))]
    if near.empty:
        return None
    at = near.index[abs(near.index - t).argmin()]
    then = float(near.loc[at]) / _between(splits, at, t)
    scale = now / (float(history.iloc[-1]) * _later(splits, history.index[-1].date()))
    return then * scale


def _between(splits: pd.Series, a: pd.Timestamp, b: pd.Timestamp) -> float:
    """The split ratios from a to b multiplied together (b before a: their inverse), to carry a count from a to b."""
    lo, hi = min(a, b), max(a, b)
    x = splits[(splits.index > lo) & (splits.index <= hi)]
    r = float(x.prod()) if len(x) else 1.0
    return 1 / r if b > a else r


def _later(splits: pd.Series, day: date) -> float:
    """The product of the split ratios after day (1.0 if none)."""
    after = splits[splits.index > pd.Timestamp(day)]
    return float(after.prod()) if len(after) else 1.0


def cap_verdict(ours: float, theirs: float) -> tuple[Verdict, str]:
    x = ours / theirs
    off = max(x, 1 / x)
    text = f"FMP ${ours / 1e9:,.2f}B, Yahoo shares x close ${theirs / 1e9:,.2f}B ({x:,.1f}x)"
    return ("wrong", text) if off >= CAP_OFF else ("real", text)


def price_verdict(ours: float, theirs: float) -> tuple[Verdict, str]:
    off = abs(ours / theirs - 1)
    text = f"close {ours:,.2f}, Yahoo {theirs:,.2f} ({off:.0%} apart)"
    return ("wrong", text) if off > PRICE_OFF else ("real", text)


def split_verdict(splits: pd.Series, day: date, ratio: float) -> tuple[Verdict, str]:
    near = splits[(splits.index >= pd.Timestamp(day - timedelta(days=SPLIT_DAYS)))
                  & (splits.index <= pd.Timestamp(day + timedelta(days=SPLIT_DAYS)))]
    same = near[(near / ratio - 1).abs() <= SPLIT_RATIO_OFF]
    if len(same):
        return "real", f"Yahoo has the same split ({same.index[0]:%Y-%m-%d}, ratio {same.iloc[0]:.4g})"
    if len(near):
        return "wrong", f"Yahoo has ratio {near.iloc[0]:.4g} on {near.index[0]:%Y-%m-%d}, not {ratio:.4g}"
    return "wrong", f"Yahoo has no split within {SPLIT_DAYS} days of {day}"
