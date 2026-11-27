"""Data checks, suspect values and manual review.

Checks: each one is a small function that returns a CheckResult. Level block = if it fails, this update is not committed
and no result files are written that day;
warn = commit as usual and flag it in the UI. detail is written in English, with the key numbers.
The daily update runs these checks on "what the data would look like if committed" (Txn.preview()) before it commits.

Suspect values (rules moved from the old qf/data/caps.py and spikes.py; they only **find** them and never fix anything
on their own; Allen's decision, 10/26):
- Suspect market cap: cap is more than 3x "reported shares x close" and turnover is below 1%; or cap jumped 1.5x or more
  from the previous day while the price did not.
- Suspect price: a one-day move of more than 50% that comes back to within 20% of the pre-jump level within 10 trading
  days; all the days out there count (as one run).
  2026-11-26 relaxed from "comes back the next day": in real data USDE (2024-2026) jumps back and forth between 13
  dollars and 1 dollar, often staying for several days,
  and the old rule found only the 17 next-day-return days of the past year, now it finds 71; QNC (2015-2016) jumps
  between 0.08 dollars and several thousand dollars.
  Comparison uses split-adjusted prices; a split itself is not a jump.
Both only look at cap above $1 billion. Values a human has judged (real or wrong) are no longer listed; values judged
"wrong" are dropped when a DataPortal built with reviews reads them.
**Note (2026-11-26): no DataPortal is built with reviews anywhere yet**, so factors, models and the engine still read
the original values; a verdict only stops the review page listing the value.
Splits (kind = split, day is the split date): a split whose price did not jump in proportion blocks the whole update;
once a human has looked at it and judged it (real or wrong) it passes, and the data itself is not changed.

Verdicts live in the data_reviews table in the database (sql/030). DbReviews is the database implementation for
DataPortal, MemoryReviews the in-memory one.
"""
import hashlib
import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal, Protocol

import numpy as np
import pandas as pd

from quantlab.contracts.schemas import TABLES
from quantlab.core import NY
from quantlab.data import calendar as cal
from quantlab.data.store import Store

MIN_COVERAGE = 0.90            # securities with a price today must be at least this share of the previous trading day
MAX_FETCH_FAILURES = 0.02      # securities that could not be fetched are at most this share
MIN_CAP_COVERAGE = 0.95        # among securities with a price, at least this share have a market cap
SPLIT_RANGE = (0.5, 2.0)       # split day: raw close x ratio / previous raw close should fall in this range

LARGE = 1e9                    # suspect values only look at cap above $1 billion
SHARES_X = 3.0                 # cap is more than this many times "reported shares x close" ...
SHARES_TURNOVER = 0.01         # ... and 20-day average traded value is under 1% of cap
JUMP_X = 1.5                   # cap jumped from the previous day by this factor more than the price changed
SPIKE = 0.5                    # a one-day move of more than 50% ...
COME_BACK = 0.2                # ... that comes back to within 20% of the pre-jump close ...
COME_BACK_SESSIONS = 10        # ... waiting at most this many trading days
SUSPECT_SESSIONS = 10          # the daily check only looks at suspect values in this many recent trading days
# the console review page looks at suspect values over this many days (the pipeline computes and stores them in
# data_flags)
REVIEW_DAYS = 365
FLAG_TABLES = ("prices_daily", "market_cap", "splits", "statements")    # suspect values depend only on these tables
FLAG_COLUMNS = ["sid", "date", "rn", "value", "reason", "_size"]         # columns of the flags that suspects needs
# own full-adjusted daily return differing from FMP's by more than 0.5% counts as a mismatch
ADJUST_TOLERANCE = 0.005
ADJUST_MAX_BAD = 0.02          # mismatched securities are at most this share of the sample
# of companies that announced a few days ago, at least this share already have that period's statements
FRESH_MIN = 0.9
FX_STALE_SESSIONS = 5          # every currency in use must have an FX rate within this many recent trading days
FX_JUMP = 0.15                 # an FX rate moving more than 15% in a day needs a human look

Kind = Literal["cap", "price"]                     # kind of suspect value
ReviewKind = Literal["cap", "price", "split"]       # kind of verdict: suspect values, plus splits that do not add up


@dataclass(frozen=True)
class CheckResult:
    """items: the specific things that are stuck (one JSON-serializable dict each); the console lists them for a human
    to judge;
    stored in data_checks.items (sql/032). Only checks that can be judged item by item provide it, currently
    splits.consistent."""
    name: str
    level: Literal["block", "warn"]
    ok: bool
    detail: str
    items: tuple[dict, ...] = ()


def run_checks(store: Store, day: date, failed: int = 0, tracked: int = 0, restated: int = 0, *,
               reviews: "Reviews | None" = None, adjust: CheckResult | None = None,
               open_issues: int | None = None) -> list[CheckResult]:
    """Run all checks on the store. day: the trading day the data should be updated to.
    failed / tracked / restated: number of securities that could not be fetched in this update, number that should be
    fetched, rows found changed by FMP on refetch
    (only the update process knows these; not passed when checks run alone, and the matching checks count them as 0).
    reviews: manual review verdicts; suspect-value counts only include those not yet judged; if omitted, nothing is
    treated as judged.
    adjust: result of the adjustment check (needs FMP calls, computed by the update process and passed in, see
    compare_adjusted); if omitted this item is not produced.
    open_issues: number of unhandled rows in data_issues (in the database, looked up and passed in by the caller); if
    omitted this item is not produced."""
    checks = [
        _calendar(store, day),
        _has_day(store, day),
        _coverage(store, day),
        _fetch_failures(failed, tracked),
        _keys_unique(store),
        _known_dates(store),
        _splits(store, day, reviews),
        _caps(store, day),
        _rows_jump(store),
        CheckResult("prices.restated", "warn", restated == 0,
                    f"{restated} closing prices from the last few days were changed by FMP on refetch" if restated else "No prices changed on refetch of the last few days"),
        _statements_fresh(store, day),
        _fx_coverage(store, day),
        _fx_jumps(store, day),
        _suspect_count(store, day, "cap", reviews),
        _suspect_count(store, day, "price", reviews),
    ]
    if store.has("ff_factors"):
        checks.append(_ff_fresh(store, day))
    if adjust is not None:
        checks.append(adjust)
    if open_issues is not None:
        checks.append(CheckResult("issues.open", "warn", open_issues == 0,
                                  f"{open_issues:,} open issues in the review queue" if open_issues else "Review queue is empty"))
    return checks


def blocking_failures(checks: list[CheckResult]) -> list[CheckResult]:
    return [c for c in checks if c.level == "block" and not c.ok]


# -- Block level --

def _calendar(store: Store, day: date) -> CheckResult:
    """Trading days in the data match the NYSE calendar. If not: either FMP missed a day, or the calendar library needs
    updating."""
    have = [d.date() for d in store.read("calendar", ["date"], "true order by date")["date"]]
    if not have:
        return CheckResult("calendar.matches_exchange", "block", False, "calendar table is empty")
    # have = [d for d in have if d <= day]                    # only check up to day; data newer than day is not an
    # error
    have = [d for d in have if d <= day]
    if not have:
        return CheckResult("calendar.matches_exchange", "block", False, f"calendar table has no days on or before {day}")
    want = cal.sessions_between(have[0], day)
    missing, extra = sorted(set(want) - set(have)), sorted(set(have) - set(want))
    ok = not missing and not extra
    detail = (f"{have[0]} to {day}: all {len(want):,} trading days match" if ok else
              f"{len(missing)} days missing ({', '.join(map(str, missing[:5]))}), {len(extra)} extra ({', '.join(map(str, extra[:5]))})")
    return CheckResult("calendar.matches_exchange", "block", ok, detail)


def _has_day(store: Store, day: date) -> CheckResult:
    n = store.sql("select count(*) as n from prices_daily p join symbols y on y.sid = p.sid "
                  "where p.date = ? and y.symbol_fmp = 'SPY'", [day])["n"].iloc[0]
    return CheckResult("prices.has_day", "block", bool(n), f"SPY {'has' if n else 'has no'} price for {day}")


def _coverage(store: Store, day: date) -> CheckResult:
    prev = cal.prev_session(day)
    got = store.sql("select date, count(*) as n from prices_daily where date in (?, ?) group by date", [day, prev])
    n = {d.date(): int(k) for d, k in zip(got["date"], got["n"], strict=True)}
    today, before = n.get(day, 0), n.get(prev, 0)
    ok = today > 0 and (before == 0 or today >= MIN_COVERAGE * before)
    share = f" ({today / before:.1%})" if before else ""
    return CheckResult("prices.coverage", "block", ok, f"{day}: {today:,} securities with prices, {before:,} on the previous trading day{share}")


def _fetch_failures(failed: int, tracked: int) -> CheckResult:
    share = failed / tracked if tracked else 0.0
    return CheckResult("prices.fetch_failures", "block", share <= MAX_FETCH_FAILURES,
                       f"{failed:,} of {tracked:,} securities could not be fetched ({share:.1%})")


def _keys_unique(store: Store) -> CheckResult:
    """Each table's primary key is also unique across partitions. Within one partition Txn.write guarantees it; this
    checks the whole table."""
    bad = []
    for name in store.tables():
        spec = TABLES.get(name)
        if spec is None:
            continue
        key = ", ".join(f'"{k}"' for k in spec.key)
        got = store.sql(f'select count(*) as n, count(distinct ({key})) as k from "{name}"').iloc[0]
        if int(got["n"]) != int(got["k"]):
            bad.append(f"{name} has {int(got['n']) - int(got['k']):,} duplicate rows")
    return CheckResult("keys.unique", "block", not bad,
                       "; ".join(bad) if bad else f"Primary keys are unique in all {len(store.tables())} tables")


def _known_dates(store: Store) -> CheckResult:
    """known_date has no nulls and all values are trading days (using the NYSE calendar, so days outside the data range
    can be checked too)."""
    bad = []
    for name in store.tables():
        spec = TABLES.get(name)
        if spec is None or "known_date" not in spec.columns:
            continue
        got = store.sql(f'select known_date, count(*) as n from "{name}" group by 1')
        nulls = int(got.loc[got["known_date"].isna(), "n"].sum())
        days = got.dropna(subset=["known_date"])
        off = days[[not cal.is_session(d.date()) for d in days["known_date"]]]
        if nulls:
            bad.append(f"{name} has {nulls:,} rows with empty known_date")
        if len(off):
            example = ", ".join(str(d.date()) for d in off["known_date"][:3])
            bad.append(f"{name} has {int(off['n'].sum()):,} rows whose known_date is not a trading day ({example})")
    return CheckResult("known.not_null", "block", not bad, "; ".join(bad) if bad else "known_date is always set and always a trading day")


def _splits(store: Store, day: date, reviews: "Reviews | None" = None) -> CheckResult:
    """Splits in the last 10 days: the raw price on the split day should jump in proportion. A mismatch means the split
    was recorded wrongly, or the prices are already adjusted.
    Splits a human has judged (data_reviews with kind = split, day = split date) no longer block: used when FMP is
    inconsistent with itself and cannot be fixed
    (SOS on 2026-11-24: the split date moved from 11-19 to 11-20, and the refetched raw prices changed too)."""
    since = day - timedelta(days=10)
    rows = store.sql("""
        select s.sid, s.date, s.ratio, p.close, q.close as prev_close
        from splits s
        join prices_daily p on p.sid = s.sid and p.date = s.date
        asof join prices_daily q on q.sid = s.sid and q.date < s.date
        where s.date > ? and s.date <= ?""", [since, day])
    if rows.empty:
        return CheckResult("splits.consistent", "block", True, "No splits in the last 10 days")
    move = rows["close"] * rows["ratio"] / rows["prev_close"]
    bad = rows[(move < SPLIT_RANGE[0]) | (move > SPLIT_RANGE[1])]
    seen = _reviewed(bad, (reviews or MemoryReviews()).verdicts("split"))
    passed = f" ({int(seen.sum())} mismatches already reviewed)" if seen.any() else ""
    bad = bad[~seen]
    if bad.empty:
        return CheckResult("splits.consistent", "block", True, f"Splits in the last 10 days: {len(rows)}, all moved the price by the ratio{passed}")
    names = _current_symbols(store)
    items = tuple({"kind": "split", "sid": int(r.sid), "symbol": _plain_symbol(names.get(int(r.sid))),
                   "day": f"{r.date:%Y-%m-%d}", "ratio": float(r.ratio), "close": float(r.close),
                   "prev_close": float(r.prev_close), "move": float(r.close * r.ratio / r.prev_close)}
                  for r in bad.itertuples())
    listed = ", ".join(f"{x['symbol'] or '?'} (sid {x['sid']}) {x['day']}" for x in items[:8])
    return CheckResult("splits.consistent", "block", False,
                       f"{len(bad)} splits did not move the price by the ratio: {listed}{passed}. "
                       f"Once checked, record a verdict to release: console Data → Review → Mismatched splits, "
                       f"or ql data review --kind split --symbol <symbol> --from <split day> --verdict real|wrong --by <name>",
                       items)


def _plain_symbol(x) -> str | None:
    return None if x is None or (isinstance(x, float) and pd.isna(x)) else str(x)


def _reviewed(rows: pd.DataFrame, seen: pd.DataFrame) -> pd.Series:
    """Whether each row of rows (sid, date) has a verdict."""
    if rows.empty or seen.empty:
        return pd.Series(False, index=rows.index)
    done = pd.MultiIndex.from_frame(seen[["sid", "date"]].astype({"sid": "int64"}).assign(date=lambda d: pd.to_datetime(d["date"])))
    key = pd.MultiIndex.from_frame(rows[["sid", "date"]].astype({"sid": "int64"}).assign(date=lambda d: pd.to_datetime(d["date"])))
    return pd.Series(key.isin(done), index=rows.index)


def _caps(store: Store, day: date) -> CheckResult:
    got = store.sql("""
        select count(*) as priced, count(c.market_cap) as capped
        from prices_daily p left join market_cap c on c.sid = p.sid and c.date = p.date
        where p.date = ?""", [day]).iloc[0]
    priced, capped = int(got["priced"]), int(got["capped"])
    ok = priced > 0 and capped >= MIN_CAP_COVERAGE * priced
    share = f" ({capped / priced:.1%})" if priced else ""
    return CheckResult("caps.coverage", "block", ok, f"{day}: {capped:,} of {priced:,} priced securities have a market cap{share}")


# -- Warn level --

def _rows_jump(store: Store, history: int = 20) -> CheckResult:
    """Rows added to each table by this update (spread per trading day), compared with the last few daily updates: warn
    if fewer, or more than two times the previous maximum."""
    chain = _manifests(store, history + 1)
    if len(chain) < 2:
        return CheckResult("rows.jump", "warn", True, "No previous version to compare with")
    deltas = [_delta(a, b) for a, b in zip(chain, chain[1:], strict=False)
              if a.get("note", "").startswith(("Daily update", "每日更新")) or a is chain[0]]
    now, past = deltas[0], deltas[1:]
    if len(past) < 5:
        return CheckResult("rows.jump", "warn", True, f"Only {len(past)} earlier daily updates, not enough to compare")
    odd = []
    for table, n in sorted(now.items()):
        before = [d.get(table, 0) for d in past]
        top = max(before)
        if n < 0 or n > 3 * top + 100:
            odd.append(f"{table} {n:+,.0f} rows/day (previous max {top:,.0f})")
    return CheckResult("rows.jump", "warn", not odd,
                       "; ".join(odd) if odd else f"New rows per table are normal compared with the last {len(past)} updates")


def _manifests(store: Store, n: int) -> list[dict]:
    """Count n manifests back from the store's version (including itself), newest first."""
    out, m = [store.manifest], store.manifest
    while len(out) < n and m.get("parent"):
        path = store.root / "manifests" / f"{m['parent']}.json"
        if not path.exists():
            break
        m = json.loads(path.read_text())
        out.append(m)
    return out


def _delta(new: dict, old: dict) -> dict[str, float]:
    """Rows added to each table between two manifests, divided by the number of trading days added (when several missed
    days were backfilled together, spread per day)."""
    rows = lambda m, t: m["tables"].get(t, {}).get("rows", 0)          # noqa: E731
    days = max(1, rows(new, "calendar") - rows(old, "calendar"))
    tables = set(new["tables"]) | set(old["tables"])
    return {t: (rows(new, t) - rows(old, t)) / days for t in tables if t != "calendar"}


def _statements_fresh(store: Store, day: date) -> CheckResult:
    """Companies that announced earnings 3-5 trading days ago: do they now have that period's statements (period end
    within 120 days before the announcement)."""
    if not store.has("earnings"):
        return CheckResult("statements.fresh", "warn", True, "No earnings table yet, skipped")
    sessions = cal.sessions_between(day - timedelta(days=14), day)
    if len(sessions) < 6:
        return CheckResult("statements.fresh", "warn", True, "Not enough trading days, skipped")
    lo, hi = sessions[-6], sessions[-4]
    got = store.sql("""
        select e.sid, e.announce_date,
               exists (select 1 from statements s where s.sid = e.sid and s.freq = 'Q'
                       and s.period_end <= e.announce_date and s.period_end >= e.announce_date - 120) as have
        from earnings e join securities c on c.sid = e.sid
        where e.announce_date >= ? and e.announce_date <= ? and e.eps_actual is not null
          and c.security_type = 'common' and not c.is_adr and c.last_date is null""", [lo, hi])
    if got.empty:
        return CheckResult("statements.fresh", "warn", True, f"No companies reported earnings from {lo} to {hi}")
    share = got["have"].mean()
    missing = got.loc[~got["have"], "sid"].astype(int).tolist()
    detail = f"{int(got['have'].sum()):,} of {len(got):,} companies that reported from {lo} to {hi} already have that quarter's statement ({share:.0%})"
    if missing:
        detail += f"; missing sids: {', '.join(map(str, missing[:8]))}"
    return CheckResult("statements.fresh", "warn", share >= FRESH_MIN, detail)


def _fx_coverage(store: Store, day: date) -> CheckResult:
    """Currencies used in statements (excluding USD) all have an FX rate within the last FX_STALE_SESSIONS trading days.
    Without it conversion is impossible and fundamentals factors would be empty."""
    used = store.sql("select distinct upper(currency) as c from statements "
                     "where currency is not null and upper(currency) <> 'USD'")["c"].tolist()
    if not used:
        return CheckResult("fx.coverage", "warn", True, "Statements only use USD")
    cut = cal.sessions_between(day - timedelta(days=20), day)[-FX_STALE_SESSIONS]
    have = store.sql("select currency, max(date) as last from fx_daily where date <= ? group by 1", [day])
    last = dict(zip(have["currency"], have["last"], strict=True))
    stale = sorted(c for c in used if c not in last or last[c] < pd.Timestamp(cut))
    detail = (f"All {len(used)} foreign currencies used in statements have FX rates in the last {FX_STALE_SESSIONS} trading days" if not stale else
              f"{len(stale)} of {len(used)} foreign currencies used in statements have no FX rate in the last {FX_STALE_SESSIONS} trading days: "
              + ", ".join(f"{c} ({last[c].date() if c in last else 'none'})" for c in stale[:8]))
    return CheckResult("fx.coverage", "warn", not stale, detail)


# French publishes 3-4 weeks late; if the latest month end is more than 75 days from today, most likely we failed to
# fetch or he stopped updating
FF_STALE_DAYS = 75


def _ff_fresh(store: Store, day: date) -> CheckResult:
    """Fama-French factors (for research): the latest month end is within FF_STALE_DAYS days of day. Warn level: it does
    not affect the daily results."""
    last = store.sql("select max(date) as d from ff_factors where freq = 'M'")["d"].iloc[0]
    if pd.isna(last):
        return CheckResult("ff.fresh", "warn", False, "ff_factors has no monthly data")
    age = (pd.Timestamp(day) - pd.Timestamp(last)).days
    return CheckResult("ff.fresh", "warn", age <= FF_STALE_DAYS,
                       f"Fama-French monthly data ends {pd.Timestamp(last).date()}, {age} days ago (warns after {FF_STALE_DAYS} days)")


def _fx_jumps(store: Store, day: date) -> CheckResult:
    """FX rates that moved more than 15% in one day within the last SUSPECT_SESSIONS trading days: most likely wrong
    values from FMP, needs a human look."""
    first = cal.sessions_between(day - timedelta(days=30), day)[-SUSPECT_SESSIONS:][0]
    x = store.sql("""
        select * from (
            select currency, date, usd_per_unit, lag(usd_per_unit) over (partition by currency order by date) as prev
            from fx_daily where date >= ?::date - 20 and date <= ?)
        where date >= ? and abs(usd_per_unit / prev - 1) > ?""", [first, day, first, FX_JUMP])
    if x.empty:
        return CheckResult("fx.jumps", "warn", True, f"No FX rate moved more than {FX_JUMP:.0%} in a day in the last {SUSPECT_SESSIONS} trading days")
    items = ", ".join(f"{r.currency} {r.date:%m-%d} ({r.usd_per_unit / r.prev - 1:+.0%})" for r in x.head(8).itertuples())
    return CheckResult("fx.jumps", "warn", False, f"{len(x)} FX rates moved more than {FX_JUMP:.0%} in a day in the last {SUSPECT_SESSIONS} trading days, please check: {items}")


def _suspect_count(store: Store, day: date, kind: Kind, reviews: "Reviews | None") -> CheckResult:
    first = cal.sessions_between(day - timedelta(days=30), day)[-SUSPECT_SESSIONS:][0]
    s = suspects(store, kind, reviews or MemoryReviews(), first=first, last=day)
    what = "market caps" if kind == "cap" else "prices"
    if s.empty:
        return CheckResult(f"{kind}s.suspects", "warn", True, f"No unreviewed suspect {what} in the last {SUSPECT_SESSIONS} trading days")
    names = ", ".join(f"{r.symbol} {r.date:%m-%d}" for r in s.head(6).itertuples())
    return CheckResult(f"{kind}s.suspects", "warn", False,
                       f"{len(s)} suspect {what} waiting for review in the last {SUSPECT_SESSIONS} trading days: {names}")


def compare_adjusted(own: pd.DataFrame, fmp: pd.DataFrame, sampled: int) -> CheckResult:
    """Compare daily returns from our own full-adjusted computation with daily returns from FMP's dividend-adjusted
    prices. Pure function.
    own, fmp: columns sid, date, ret (daily return). sampled: how many securities were sampled (including those that
    could not be fetched).
    A security counts as mismatched if any one day differs by more than 0.5%; warn if mismatched securities exceed 2% of
    the sample."""
    both = own.merge(fmp, on=["sid", "date"], suffixes=("_own", "_fmp")).dropna()
    if both.empty:
        return CheckResult("adjust.matches_fmp", "warn", True, f"Sampled {sampled} securities, no days to compare")
    diff = (both["ret_own"] - both["ret_fmp"]).abs()
    bad = sorted(both.loc[diff > ADJUST_TOLERANCE, "sid"].astype(int).unique())
    n = both["sid"].nunique()
    detail = (f"Sampled {sampled}, compared {n} over {len(both):,} trading days: max daily return gap {diff.max():.4f}, "
              f"{len(bad)} securities off by more than {ADJUST_TOLERANCE:.1%}")
    if bad:
        detail += f" (sid {', '.join(map(str, bad[:8]))})"
    return CheckResult("adjust.matches_fmp", "warn", len(bad) <= ADJUST_MAX_BAD * max(n, 1), detail)


# -- Suspect values --

class Reviews(Protocol):
    """Manual review verdicts. verdicts returns columns sid, date, verdict ("real" / "wrong")."""

    def verdicts(self, kind: ReviewKind) -> pd.DataFrame: ...


@dataclass
class MemoryReviews:
    """In-memory verdicts. rows: columns kind, sid, date, verdict. For tests and for when there is no database."""
    rows: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=["kind", "sid", "date", "verdict"]))

    def verdicts(self, kind: ReviewKind) -> pd.DataFrame:
        r = self.rows[self.rows["kind"] == kind]
        return pd.DataFrame({"sid": r["sid"].astype("int64"), "date": pd.to_datetime(r["date"]),
                             "verdict": r["verdict"]}).reset_index(drop=True)

    def set(self, kind: ReviewKind, sid: int, day: date, verdict: str) -> None:
        keep = ~((self.rows["kind"] == kind) & (self.rows["sid"] == sid) & (pd.to_datetime(self.rows["date"]) == pd.Timestamp(day)))
        new = pd.DataFrame([{"kind": kind, "sid": sid, "date": pd.Timestamp(day), "verdict": verdict}])
        self.rows = pd.concat([self.rows[keep], new], ignore_index=True) if keep.any() else new


class DbReviews:
    """Verdicts in the database (data_reviews table). connect: () -> a context manager for a database connection.
    Each kind of verdict is read once on first use and then cached (verdicts do not change within a run); create a new
    one to re-read."""

    def __init__(self, connect: Callable):
        self._connect = connect
        self._cache: dict[str, pd.DataFrame] = {}

    def verdicts(self, kind: ReviewKind) -> pd.DataFrame:
        if kind not in self._cache:
            with self._connect() as conn:
                rows = conn.execute("select sid, day, verdict from data_reviews where kind = %s order by sid, day",
                                    (kind,)).fetchall()
            self._cache[kind] = pd.DataFrame({"sid": pd.Series([r["sid"] for r in rows], dtype="int64"),
                                              "date": pd.to_datetime(pd.Series([r["day"] for r in rows], dtype=object)),
                                              "verdict": pd.Series([r["verdict"] for r in rows], dtype=object)})
        return self._cache[kind]


def flags(store: Store, kind: Kind, *, first: date | None = None, last: date | None = None) -> pd.DataFrame:
    """Suspect values found by the rules, judged or not, one row per day. This is the heavy step: it scans all prices
    and caps over the range,
    and the full history (about 20 million rows each in 2026-11) peaks at 5 GB of memory, so the console scans only a
    recent window and caches it by data version (api/internal/data.py).
    The result depends only on the data version and first / last; verdicts are filtered afterwards by suspects."""
    if kind == "cap":
        return _cap_flags(store, first, last)
    if kind == "price":
        return _price_flags(store, first, last)
    raise ValueError(f"kind must be cap or price, not {kind!r}")


def flags_key(store: Store) -> str:
    """Fingerprint of the files of the tables suspect values use (FLAG_TABLES): if the files did not change, the
    computed flags are identical.
    Not the data version: writing the factor table every day also changes the version, while suspect values stay the
    same."""
    parts = {t: sorted(p["sha256"] for p in store.manifest["tables"].get(t, {}).get("partitions", {}).values())
             for t in FLAG_TABLES}
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:32]


def review_since(store: Store) -> date | None:
    """The day the console review page starts from: REVIEW_DAYS days before the day the data is updated to. None if the
    data directory is empty."""
    last = store.info("calendar")["max_date"]
    return None if not last else date.fromisoformat(last) - timedelta(days=REVIEW_DAYS)


def suspects(store: Store, kind: Kind, reviews: Reviews, *, first: date | None = None,
             last: date | None = None, flagged: pd.DataFrame | None = None) -> pd.DataFrame:
    """Suspect values not yet judged: columns sid, symbol, date, value, reason, plus last_date, days.
    Several consecutive suspect trading days form a run and give only one row: date is the first day of the run,
    last_date the last, days the number of days,
    value is the first day's value. Judged days do not count in a run. first / last: only look at this range (default
    all). Sorted by cap, largest first.
    flagged: already computed flags(store, kind, first=, last=) (cached); if given it is not recomputed."""
    if kind not in ("cap", "price"):
        raise ValueError(f"kind must be cap or price, not {kind!r}")
    flagged = flags(store, kind, first=first, last=last) if flagged is None else flagged
    seen = reviews.verdicts(kind)
    if len(flagged) and len(seen):
        done = pd.MultiIndex.from_frame(seen[["sid", "date"]].assign(sid=seen["sid"].astype("int64"),
                                                                     date=pd.to_datetime(seen["date"])))
        flagged = flagged[~pd.MultiIndex.from_frame(flagged[["sid", "date"]].astype({"sid": "int64"})).isin(done)]
    cols = ["sid", "symbol", "date", "value", "reason", "last_date", "days"]
    if flagged.empty:
        return pd.DataFrame(columns=cols)
    f = flagged.sort_values(["sid", "rn"])
    f["run"] = (f["rn"] != f.groupby("sid")["rn"].shift() + 1).cumsum()
    g = f.groupby("run")
    out = g.first()
    out["last_date"], out["days"] = g["date"].max(), g.size()
    out["symbol"] = out["sid"].map(_current_symbols(store))
    return out.sort_values("_size", ascending=False)[cols].reset_index(drop=True)


def _current_symbols(store: Store) -> pd.Series:
    y = store.read("symbols", ["sid", "symbol_pub"], "end_date is null")
    return pd.Series(y["symbol_pub"].to_numpy(), index=y["sid"].astype("int64").to_numpy())


def _span(first: date | None, last: date | None, lookback: int) -> tuple[str, list]:
    """Date range for fetching: fetch lookback days before first (needed for the previous day and the 20-day
    average)."""
    cond, args = [], []
    if first is not None:
        cond.append("date >= ?")
        args.append(first - timedelta(days=lookback))
    if last is not None:
        cond.append("date <= ?")
        # args.append(last + timedelta(days=20))       # the price rule must look ahead COME_BACK_SESSIONS trading days
        args.append(last + timedelta(days=20))
    return (" and ".join(cond) or "true"), args


def _cap_flags(store: Store, first: date | None, last: date | None) -> pd.DataFrame:
    cond, args = _span(first, last, 45)
    x = store.sql(f"""
        with p as (
            select p.sid, p.date, p.close, p.volume, c.market_cap,
                   row_number() over w as rn,
                   lag(p.close) over w as prev_close, lag(c.market_cap) over w as prev_cap,
                   avg(p.close * p.volume) over (partition by p.sid order by p.date rows between 19 preceding and current row) as dollar_volume
            from (select * from prices_daily where {cond}) p
            join (select * from market_cap where {cond}) c on c.sid = p.sid and c.date = p.date
            window w as (partition by p.sid order by p.date)
        )
        select p.*, coalesce(s.ratio, 1.0) as ratio, st.shares_diluted
        from p
        left join splits s on s.sid = p.sid and s.date = p.date
        asof left join (select sid, known_date, shares_diluted from statements
                        where freq = 'Q' and shares_diluted > 0) st on st.sid = p.sid and st.known_date <= p.date
        where p.market_cap >= ?""", [*args, *args, LARGE])
    x = _within(x, first, last)
    if x.empty:
        return x.assign(value=[], reason=[])
    shares_x = x["market_cap"] / (x["shares_diluted"] * x["close"])
    turnover = x["dollar_volume"] / x["market_cap"]
    jump_x = (x["market_cap"] / x["prev_cap"]) / (x["close"] * x["ratio"] / x["prev_close"])
    by_shares = (shares_x > SHARES_X) & (turnover < SHARES_TURNOVER)
    by_jump = jump_x > JUMP_X
    hit = (by_shares | by_jump).fillna(False).astype(bool).to_numpy()
    x = x.assign(shares_x=shares_x, turnover=turnover, by_shares=by_shares, by_jump=by_jump)[hit]
    x = x.assign(value=x["market_cap"], _size=x["market_cap"])
    reasons = []
    for r in x.itertuples(index=False):
        parts = []
        if r.by_shares:
            parts.append(f"market cap ${r.market_cap / 1e9:,.1f}B is {r.shares_x:.1f}x reported shares × close, daily turnover {r.turnover:.2%}")
        if r.by_jump:
            parts.append(f"market cap moved {r.market_cap / r.prev_cap:.2f}x from the day before, price only "
                         f"{r.close * r.ratio / r.prev_close:.2f}x")
        reasons.append("; ".join(parts))
    return x.assign(reason=reasons)


def _price_flags(store: Store, first: date | None, last: date | None) -> pd.DataFrame:
    cond, args = _span(first, last, 20)
    x = store.sql(f"""
        with p as (
            select p.sid, p.date, p.close, coalesce(s.ratio, 1.0) as ratio,
                   row_number() over (partition by p.sid order by p.date) as rn
            from (select * from prices_daily where {cond} and close > 0) p
            left join splits s on s.sid = p.sid and s.date = p.date
        )
        select p.*, c.market_cap as prev_cap
        from p asof left join (select sid, date, market_cap from market_cap where {cond}) c
             on c.sid = p.sid and c.date < p.date
        order by p.sid, p.date""", [*args, *args])
    empty = x.iloc[:0].assign(value=[], reason=[], _size=[])
    if x.empty:
        return empty
    # # split adjustment: multiply by the ratios of all splits up to that day, so prices before and after a split can be
    # compared directly
    ratio = x["ratio"].where(x["ratio"] > 0, 1.0)
    level = x["close"].to_numpy() * np.exp(np.log(ratio).groupby(x["sid"]).cumsum().to_numpy())
    sid, close, cap = x["sid"].to_numpy(), x["close"].to_numpy(), x["prev_cap"].to_numpy()
    starts = np.r_[0, np.flatnonzero(sid[1:] != sid[:-1]) + 1, len(x)]
    rows, reasons = [], []
    for a, b in zip(starts[:-1], starts[1:], strict=True):
        f = level[a:b]
        jumps = np.flatnonzero(np.abs(f[1:] / f[:-1] - 1) > SPIKE) + 1
        i_next = 0
        for i in jumps:
            if i < i_next:
                # continue                                  # still in the previous run
                continue
            base = f[i - 1]
            end = min(len(f), i + 1 + COME_BACK_SESSIONS)
            back = np.flatnonzero(np.abs(f[i + 1:end] / base - 1) <= COME_BACK)
            if not len(back) or not cap[a + i] >= LARGE:
                continue
            # j = i + 1 + back[0]                           # the day it came back (itself not suspect)
            j = i + 1 + back[0]
            after = "next day" if j == i + 1 else f"{j - i} trading days later"
            why = (f"close {close[a + i]:,.2f}, day before {close[a + i - 1]:,.2f} ({f[i] / base - 1:+.0%}), "
                   f"{after} {close[a + j]:,.2f} (back to {f[j] / base - 1:+.0%} of the day before)")
            for k in range(i, j):
                rows.append(a + k)
                reasons.append(why)
            i_next = j
    if not rows:
        return empty
    out = x.iloc[rows].copy()
    out["_size"] = cap[[r for r in rows]]
    out = out.assign(value=out["close"], reason=reasons)
    return _within(out, first, last)


def _within(x: pd.DataFrame, first: date | None, last: date | None) -> pd.DataFrame:
    if first is not None:
        x = x[x["date"] >= pd.Timestamp(first)]
    if last is not None:
        x = x[x["date"] <= pd.Timestamp(last)]
    return x.reset_index(drop=True)


# -- Verdicts, check results, issues: write to the database --

def set_verdict(conn, kind: ReviewKind, sid: int, day: date, verdict: Literal["real", "wrong"], by: str,
                note: str = "") -> None:
    """Record one verdict (judging the same day again overwrites). conn: an open database connection (core.db.connect).
    With kind = split, day is the split date."""
    if kind not in ("cap", "price", "split"):
        raise ValueError(f"kind must be cap, price or split, not {kind!r}")
    if verdict not in ("real", "wrong"):
        raise ValueError(f"verdict must be real or wrong, not {verdict!r}")
    if not by:
        raise ValueError("say who made the verdict (--by)")
    conn.execute("""
        insert into data_reviews (kind, sid, day, verdict, set_by, note) values (%s, %s, %s, %s, %s, %s)
        on conflict (kind, sid, day) do update
        set verdict = excluded.verdict, set_by = excluded.set_by, note = excluded.note, set_at = now()""",
                 (kind, int(sid), day, verdict, by, note))


def set_verdict_range(conn, kind: ReviewKind, sid: int, first: date, last: date, verdict: Literal["real", "wrong"],
                      by: str, note: str = "") -> int:
    """Record the same verdict for every trading day in a range (a run of consecutive suspect caps is often judged
    together). Returns the number of days recorded."""
    days = cal.sessions_between(first, last)
    for d in days:
        set_verdict(conn, kind, sid, d, verdict, by, note)
    return len(days)


def save_flags(conn, store: Store, kind: Kind, since: date | None, flagged: pd.DataFrame) -> None:
    """Store the computed flags (before verdicts) into data_flags, replacing the previous ones of this kind."""
    f = flagged[FLAG_COLUMNS]
    rows = [{"sid": int(sid), "date": pd.Timestamp(day).date().isoformat(), "rn": int(rn),
             "value": None if pd.isna(value) else float(value), "reason": str(reason),
             "size": None if pd.isna(size) else float(size)}
            for sid, day, rn, value, reason, size in f.itertuples(index=False, name=None)]
    conn.execute("""
        insert into data_flags (kind, data_key, since, flags) values (%s, %s, %s, %s::jsonb)
        on conflict (kind) do update
        set data_key = excluded.data_key, since = excluded.since, flags = excluded.flags, computed_at = now()""",
                 (kind, flags_key(store), since, json.dumps(rows, ensure_ascii=False)))


def load_flags(conn, store: Store, kind: Kind, since: date | None) -> pd.DataFrame | None:
    """The flags stored in data_flags. Not this data (fingerprint mismatch) or a different start: returns None, as if
    not computed."""
    r = conn.execute("select data_key, since, flags from data_flags where kind = %s", (kind,)).fetchone()
    if r is None or r["data_key"] != flags_key(store) or r["since"] != since:
        return None
    d = pd.DataFrame(r["flags"], columns=["sid", "date", "rn", "value", "reason", "size"])
    return pd.DataFrame({"sid": d["sid"].astype("int64"), "date": pd.to_datetime(d["date"]), "rn": d["rn"].astype("int64"),
                         "value": d["value"].astype(float), "reason": d["reason"].astype(object),
                         "_size": d["size"].astype(float)})


def precompute_flags(conn, store: Store) -> dict[str, int]:
    """Called by the daily pipeline after the data update: compute and store the suspect values (last REVIEW_DAYS days)
    the console review page needs.
    Skipped if this data is already stored. Returns the kinds and row counts computed this time."""
    since, done = review_since(store), {}
    for kind in ("cap", "price"):
        r = conn.execute("select data_key, since from data_flags where kind = %s", (kind,)).fetchone()
        if r is not None and r["data_key"] == flags_key(store) and r["since"] == since:
            continue
        f = flags(store, kind, first=since)
        save_flags(conn, store, kind, since, f)
        done[kind] = len(f)
    return done


def record_checks(conn, day: date, checks: Iterable[CheckResult], data_version: str | None = None) -> None:
    """Write one update's check results into data_checks. data_version: only present if the commit succeeded. items
    written empty if absent."""
    for c in checks:
        items = getattr(c, "items", ())
        conn.execute("insert into data_checks (day, data_version, name, level, ok, detail, items) "
                     "values (%s, %s, %s, %s, %s, %s, %s::jsonb)",
                     (day, data_version, c.name, c.level, c.ok, c.detail,
                      json.dumps(list(items), ensure_ascii=False, default=str) if items else None))


SPLIT_COLUMNS = ["sid", "symbol", "date", "value", "reason", "last_date", "days", "ratio", "close", "prev_close", "move"]


def pending_splits(conn, reviews: Reviews) -> pd.DataFrame:
    """Splits blocked by the latest split check and not yet judged, with the same columns as suspects (sid, symbol,
    date, value, reason, last_date, days),
    plus ratio, close, prev_close, move. value is the ratio, date = last_date = split date.
    Read from data_checks.items: a blocked split may exist only in that uncommitted data and cannot be computed from the
    data directory.
    Empty if the latest check passed."""
    row = conn.execute("select ok, items from data_checks where name = 'splits.consistent' "
                       "order by checked_at desc, id desc limit 1").fetchone()
    if row is None or row["ok"] or not row["items"]:
        return pd.DataFrame(columns=SPLIT_COLUMNS)
    x = pd.DataFrame([i for i in row["items"] if i.get("kind") == "split"])
    if x.empty:
        return pd.DataFrame(columns=SPLIT_COLUMNS)
    x = x.assign(date=pd.to_datetime(x["day"]), sid=x["sid"].astype("int64"))
    x = x[~_reviewed(x, reviews.verdicts("split"))]
    lo, hi = SPLIT_RANGE
    reason = [f"ratio {r.ratio:g}: split-day close {r.close:,.2f}, day before {r.prev_close:,.2f}, "
              f"{r.move:.2f}x the day before after the ratio (should be {lo:g}–{hi:g}x)" for r in x.itertuples()]
    x = x.assign(value=x["ratio"], reason=reason, last_date=x["date"], days=1)
    return x[SPLIT_COLUMNS].reset_index(drop=True)


def record_issues(conn, issues: Iterable[dict]) -> int:
    """Write the issues in an update report (UpdateReport.issues, or DataCheckFailed.issues) to data_issues. Returns how
    many were written.
    If an identical one (same kind, sid, detail) is already there and unhandled, it is not written again: the pipeline
    retries every 30 minutes,
    and something like a pending split is reported again on every daily refetch."""
    n = 0
    for x in issues:
        detail = json.dumps(x.get("detail") or {}, ensure_ascii=False, default=str)
        if conn.execute("select 1 from data_issues where status = 'open' and kind = %s and sid is not distinct from %s "
                        "and detail = %s::jsonb limit 1", (x["kind"], x.get("sid"), detail)).fetchone():
            continue
        conn.execute("insert into data_issues (kind, sid, detail) values (%s, %s, %s)", (x["kind"], x.get("sid"), detail))
        n += 1
    return n


def open_issues(conn) -> int:
    return int(conn.execute("select count(*) as n from data_issues where status = 'open'").fetchone()["n"])


# -- Stuck: the console card and ql data blocked --

# How to release each blocking check that failed. fix: review = judge item by item on the review page; wait = most
# likely FMP has not caught up yet, wait for the next scheduled retry;
# code = the data or the code itself is wrong, find out, fix, merge to main and rerun.
RELEASE: dict[str, tuple[str, str]] = {
    "calendar.matches_exchange": ("wait", "Trading days in the data don't match the NYSE calendar. If FMP missed a day, wait for it; "
                                          "the next scheduled run retries. If it persists, the calendar library is probably out of date: "
                                          "upgrade exchange_calendars and merge to main"),
    "prices.has_day": ("wait", "SPY has no price for this day yet, most likely FMP is not complete; wait for the next scheduled retry"),
    "prices.coverage": ("wait", "Over 10% fewer securities have prices than the day before, most likely FMP is not complete; wait for the next scheduled retry. If it persists, check FMP's status"),
    "prices.fetch_failures": ("wait", "Too many securities could not be fetched, most likely FMP errors or rate limits; wait for the next scheduled retry"),
    "caps.coverage": ("wait", "Too many priced securities have no market cap, most likely FMP caps are not complete; wait for the next scheduled retry"),
    "keys.unique": ("code", "Duplicate primary keys: a bug in the code that writes data. Find the table, fix it, merge to main and rerun"),
    "known.not_null": ("code", "known_date is empty or not a trading day: a bug in the code that writes data. Fix it, merge to main and rerun"),
    "splits.consistent": ("review", "The raw price did not move by the split ratio. Check each price chart and mark it real or wrong; once all are reviewed, the next scheduled run goes through (the data itself is not changed)"),
}


def blocked(conn) -> dict | None:
    """Whether the data update is stuck right now, and where; None if not stuck.
    Looks at the latest checks written to data_checks (one update's checks are written in one transaction, same
    checked_at): a blocking check failed and nothing was committed means stuck.
    Returns day (the trading day the data should be updated to), attempts (times this day was not committed),
    first_failed_at, last_failed_at,
    checks (failed blocking ones: name, detail, fix, how, items; each item carries verdict (None if not judged) and
    issues
    (unhandled issues of the same security, such as a previously recorded pending split)), pending (number not yet
    judged)."""
    last = conn.execute("select max(checked_at) as t from data_checks").fetchone()["t"]
    if last is None:
        return None
    rows = conn.execute("select day, name, level, ok, detail, items, data_version from data_checks "
                        "where checked_at = %s order by id", (last,)).fetchall()
    bad = [r for r in rows if r["level"] == "block" and not r["ok"]]
    if not bad or any(r["data_version"] for r in rows):
        return None
    day = rows[0]["day"]
    tries = conn.execute("select count(distinct checked_at) as n, min(checked_at) as first from data_checks "
                         "where day = %s and data_version is null and level = 'block' and not ok", (day,)).fetchone()
    seen = {(r["kind"], r["sid"], r["day"]): r["verdict"] for r in conn.execute(
        "select kind, sid, day, verdict from data_reviews where kind = 'split'").fetchall()}
    sids = sorted({i["sid"] for r in bad for i in (r["items"] or [])})
    related: dict[int, list[dict]] = {}
    for x in conn.execute("select id, kind, sid, detail, created_at from data_issues where status = 'open' "
                          "and sid = any(%s) order by created_at, id", (sids,)).fetchall() if sids else []:
        related.setdefault(x["sid"], []).append(x)
    checks = []
    for r in bad:
        fix, how = RELEASE.get(r["name"], ("code", "No ready-made way to release: read the detail, find the cause, then fix it"))
        items = [{**i, "verdict": seen.get((i.get("kind"), i.get("sid"), date.fromisoformat(i["day"]))),
                  "issues": related.get(i["sid"], [])}
                 for i in (r["items"] or [])]
        checks.append({"name": r["name"], "detail": r["detail"], "fix": fix, "how": how, "items": items})
    pending = sum(1 for c in checks for i in c["items"] if i["verdict"] is None)
    return {"day": day, "attempts": int(tries["n"]), "first_failed_at": tries["first"], "last_failed_at": last,
            "checks": checks, "pending": pending}


def describe_blocked(b: dict | None) -> str:
    """A paragraph to print on the command line."""
    if b is None:
        return "Data is not blocked (the last check had no blocking failures, or it was committed)"
    when = lambda t: t.astimezone(NY).strftime("%m-%d %H:%M")          # noqa: E731
    lines = [f"Data is blocked for {b['day']}: {b['attempts']} attempts not committed (first {when(b['first_failed_at'])}, "
             f"last {when(b['last_failed_at'])}, New York time). The data was not committed, so no result files will be written."]
    for c in b["checks"]:
        lines += [f"  ✗ {c['name']}: {c['detail']}", f"    How to release: {c['how']}"]
        for i in c["items"]:
            state = {"real": "reviewed: real", "wrong": "reviewed: wrong"}.get(i["verdict"], "not reviewed")
            lines.append(f"    - {i.get('symbol') or '?'} (sid {i['sid']}) {i['day']} ratio {i['ratio']:g}: {state}")
            for x in i.get("issues", []):
                lines.append(f"      Open issue for the same security #{x['id']} {x['kind']} ({x['created_at']:%Y-%m-%d}): {x['detail']}")
    if b["pending"]:
        lines.append(f"{b['pending']} not reviewed yet: console Data → Review → Mismatched splits, "
                     f"or ql data review --kind split --symbol <symbol> --from <split day> --verdict real|wrong --by <name>")
    return "\n".join(lines)


# -- Import of the old review table --

def describe_suspects(s: pd.DataFrame, kind: ReviewKind) -> str:
    """A paragraph to print on the command line."""
    what = {"cap": "market caps", "price": "prices", "split": "splits (blocking the update)"}[kind]
    if s.empty:
        return f"No unreviewed suspect {what}"
    lines = [f"{len(s)} runs of suspect {what} waiting for review (record verdicts with ql data review):"]
    for r in s.itertuples():
        span = f"{r.date:%Y-%m-%d}" + (f" to {r.last_date:%Y-%m-%d} ({r.days} days)" if r.days > 1 else "")
        lines.append(f"  {r.symbol or '?':<8} sid {r.sid:<6} {span}  {r.reason}")
    return "\n".join(lines)


def sids_of(store: Store, symbols: Sequence[str]) -> dict[str, int]:
    """Code (external or FMP spelling) -> sid, using the current codes. For the command line."""
    y = store.read("symbols", ["sid", "symbol_fmp", "symbol_pub"], "end_date is null")
    out = {}
    for s in symbols:
        hit = y[(y["symbol_pub"] == s) | (y["symbol_fmp"] == s)]
        if len(hit):
            out[s] = int(hit["sid"].iloc[0])
    return out



# -- Data directory description --

BIASES = """\
## Known biases

- **Survivorship bias (only partly fixed)**: the security list is what was trading on the load day, plus new listings from
  daily updates, plus delisted names added back from FMP's delisted list by `ql data add-delisted` (2,550, 2026-11-19).
  FMP's delisted list is fairly complete after 2021 (900–3,500 a year), has only 100–230 a year for 2016–2020, and almost
  nothing before 2016 (TIF, EMC, YHOO, LNKD, RHT and Lehman are all missing). So most companies delisted in 2006–2020 are
  still missing, more so the earlier you go. Label backtest results with this; check main conclusions on 2021 onwards.
- **Price gaps in delisted securities**: a dozen or so of the added delisted securities have price gaps of over a year. Some
  are real (MXIM went to the pink sheets in 2008 and came back); some may be FMP joining two companies that reused the same
  symbol (VLI, MRVC, NILE, ...; prices differ by tens of times across the gap). Not handled automatically.
- **Restated statements**: on the first load, backfills and imports of old caches every period has only version 1, with the
  numbers FMP gave on the fetch day (possibly already restated); known dates come from FMP's current acceptance time.
  From go-live on, daily updates append a new version only when the numbers change.
- **Placeholder acceptance times**: some FMP statements have an acceptance time less than 10 days after period end, which
  is a placeholder. For these the known date is period end + 45 days (quarterly) / 90 days (annual), and known_imputed is true.
- **Sectors**: FMP only gives the current sector. The first sector seen for a security is treated as its sector all along
  (the first row is dated at the security's first_date); a new row is added only when it changes.
- **Consensus estimates**: FMP has no historical snapshots; from go-live on we store the one we see each day (in rotation).
  Nothing before go-live.
- **Earnings announcements**: no before/after market flag, so the known date is always the 2nd trading day after the announcement.
- **Market cap**: FMP's historical market cap; FMP sometimes uses later share counts or preferred-share prices. These are
  removed by human review (data_reviews), not by an automatic rule.
"""


def describe_store(store: Store) -> str:
    """Description of the data directory (Markdown): each table's range and row count, the number of securities with
    data per year, known biases. Computed from the data."""
    lines = ["# Data catalog", "", f"Generated by `ql data catalog` from data version `{store.version}`.", "",
             "## Tables", "", "| Table | Rows | Date range | Securities |", "|---|---:|---|---:|"]
    for name in store.tables():
        i = store.info(name)
        n = (int(store.sql(f'select count(distinct sid) as n from "{name}"')["n"].iloc[0])
             if "sid" in TABLES.get(name, TABLES["calendar"]).columns else "")
        span = f"{i['min_date']} to {i['max_date']}" if i["min_date"] else ""
        lines.append(f"| `{name}` | {i['rows']:,} | {span} | {n if n == '' else f'{n:,}'} |")
    year = {}
    for name, col, cond in (("prices_daily", "date", "true"), ("market_cap", "date", "true"),
                            ("statements", "period_end", "freq = 'Q'"), ("statements", "period_end", "freq = 'A'"),
                            ("earnings", "announce_date", "true"), ("ratings", "date", "true")):
        if not store.has(name):
            continue
        label = {"statements": "quarterly" if "Q" in cond else "annual"}.get(name, name)
        got = store.sql(f'select year("{col}") as y, count(distinct sid) as n from "{name}" where {cond} group by 1')
        for y, n in zip(got["y"], got["n"], strict=True):
            year.setdefault(int(y), {})[label] = int(n)
    if year:
        labels = list(dict.fromkeys(k for v in year.values() for k in v))
        lines += ["", "## Securities with data per year", "", "| Year | " + " | ".join(labels) + " |",
                  "|---|" + "---:|" * len(labels)]
        for y in sorted(year):
            lines.append(f"| {y} | " + " | ".join(f"{year[y].get(k, 0):,}" for k in labels) + " |")
    return "\n".join(lines) + "\n\n" + BIASES
