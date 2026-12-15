"""A second opinion on what stops the update (2026-12-15): suspect market caps, suspect prices and splits that don't add
up are checked against Yahoo Finance before a person is asked.

    kind    Yahoo agrees                                       Yahoo disagrees                      Yahoo has nothing
    cap     cap within CAP_OFF of Yahoo's shares x close       off by CAP_OFF or more: wrong        a person judges
    price   close within PRICE_OFF of Yahoo's close            further off: wrong                   (ql data review)
    split   the same split within SPLIT_DAYS days              no such split: wrong

Most suspect caps are FMP's share count gone wrong (small companies shown at $100B+), which Yahoo shows plainly. Yahoo's
shares are its implied shares outstanding, every share class counted (as FMP's cap does): with only the traded class,
IBKR, SYM or LILA were 4-5x apart and the line had to be 10x, which let BRK.B through at FMP's $2.1T (twice the
company). Counting every class they agree within 1.2x, so the line is 1.5x (2026-12-15). The verdicts go to reviews.csv like a person's, by
"yahoo"; a person can change any of them in ql data review.

Only the items a check stopped on are asked about (a few dozen requests per update). Yahoo's interface is unofficial: when
it fails or doesn't know the symbol, the item stays for a person, so nothing wrong gets through for want of an answer.
Tests never reach Yahoo: tests/conftest.py replaces source() with a fake.
"""
from __future__ import annotations

import logging
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal, Protocol

import pandas as pd

log = logging.getLogger(__name__)

BY = "yahoo"                 # set_by of its verdicts in reviews.csv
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
            log.warning("Yahoo shares for %s: %s", symbol, e)
            return None
        n = info.get("impliedSharesOutstanding") or info.get("sharesOutstanding")
        return float(n) if n else None

    def splits(self, symbol: str) -> pd.Series | None:
        try:
            s = self._ticker(symbol).splits
        except Exception as e:  # noqa: BLE001  (as above)
            log.warning("Yahoo splits for %s: %s", symbol, e)
            return None
        return _naive(s)

    def closes(self, symbol: str, first: date, last: date) -> pd.Series | None:
        try:
            h = self._ticker(symbol).history(start=first, end=last + timedelta(days=1), auto_adjust=False)
        except Exception as e:  # noqa: BLE001  (as above)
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


def settle(checks, closes_of, src: Source) -> list[Decision]:
    """Ask src about every item of the failed CHECKS. closes_of(sid, day) gives our own raw close (for the cap check).
    Returns one Decision per item src could answer; the rest stay for a person."""
    out = []
    known: dict[str, tuple[float, pd.Series] | None] = {}
    for c in checks:
        if c.ok or c.name not in CHECKS:
            continue
        for item in c.items:
            symbol = item.get("symbol")
            if not symbol:
                continue
            if symbol not in known:              # a symbol Yahoo has no shares for is one it doesn't know
                shares = src.shares(symbol)
                splits = src.splits(symbol) if shares else None
                known[symbol] = (shares, splits) if shares and splits is not None else None
            if known[symbol] is None:
                continue
            d = _judge(item, symbol, *known[symbol], closes_of, src)
            if d is not None:
                out.append(d)
    return out


def _judge(item: dict, symbol: str, shares: float, splits: pd.Series, closes_of, src: Source) -> Decision | None:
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
        theirs = shares / later * close
        return decide(*cap_verdict(float(item["value"]), theirs))
    if kind == "price":
        closes = src.closes(symbol, first, first)
        mine = closes_of(sid, first)
        if closes is None or closes.empty or not mine:
            return None
        return decide(*price_verdict(mine, float(closes.iloc[-1]) * later))
    return None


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
