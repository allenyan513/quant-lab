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
Both only look at cap above $1 billion.
- Suspect dividend (2026-12-18): the amount is at or above the raw close of the trading day before its ex-date (with a
  split that day, at or above the close in post-split shares too): no real dividend can be, since the stock would be
  worth nothing after it. FMP has WHLR paying $340 a share in 2017 on an $11 stock (the real one was about $0.34). Every
  size of company counts: a short of a micro-cap pays it too. Real spin-offs and special dividends of 50-99% of the
  price exist (MO 2008, Philip Morris; EXPE 2011, TripAdvisor), so the line is the price itself. Values a human has judged (real or wrong) are no longer listed. Values judged
"wrong" are copied by the daily update into the wrong_values table (wrong_values below), and every DataPortal leaves
them out (2026-12-02): features, models, the engine and research all read the same, per data version.
Splits (kind = split, day is the split date): a split whose price did not jump in proportion stops the update. A person
judges it: "real" lets it through, "wrong" leaves the split out of the data (prices adjust as if it never happened).

Nothing a person can judge gets into the data unjudged (Allen, 2026-12-14): a mismatched split and an unjudged suspect
cap or price in the recent window are block-level checks; `ql data review` (quantlab/data/review.py) walks them, and
the next update goes through. From 2026-12-01 to 12-14 a bad split quarantined its stock instead; that was removed as
too much machinery next to review.

Verdicts live in <data>/reviews.csv (FileReviews; 2026-12-14, before in a database table), MemoryReviews is the in-memory one.
Check results and issues found by an update are files beside the data too: jobs/checks/<day>.json and jobs/issues.json.
"""
import io
import json
import threading
from collections.abc import Iterable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from typing import Literal, Protocol

import numpy as np
import pandas as pd

from quantlab.data import calendar as cal
from quantlab.data import notes
from quantlab.data.blocked import RELEASE, blocked, describe_blocked  # noqa: F401  (re-exported)
from quantlab.data.schemas import TABLES
from quantlab.data.store import Store

MIN_COVERAGE = 0.90            # securities with a price today must be at least this share of the previous trading day
MAX_FETCH_FAILURES = 0.02      # securities that could not be fetched are at most this share
MIN_CAP_COVERAGE = 0.95        # among securities with a price, at least this share have a market cap
SPLIT_RANGE = (0.5, 2.0)       # split day: raw close x ratio / previous raw close should fall in this range
DIVIDEND_X = 1.0               # a dividend at or above this share of the raw close before its ex-date is suspect

LARGE = 1e9                    # suspect values only look at cap above $1 billion
SHARES_X = 3.0                 # cap is more than this many times "reported shares x close" ...
SHARES_TURNOVER = 0.01         # ... and 20-day average traded value is under 1% of cap
JUMP_X = 1.5                   # cap jumped from the previous day by this factor more than the price changed
SPIKE = 0.5                    # a one-day move of more than 50% ...
COME_BACK = 0.2                # ... that comes back to within 20% of the pre-jump close ...
COME_BACK_SESSIONS = 10        # ... waiting at most this many trading days
SUSPECT_SESSIONS = 10          # the daily check only looks at suspect values in this many recent trading days
FLAG_COLUMNS = ["sid", "date", "rn", "value", "reason", "_size"]         # columns of the flags that suspects needs
# own full-adjusted daily return differing from FMP's by more than 0.5% counts as a mismatch
ADJUST_TOLERANCE = 0.005
ADJUST_MAX_BAD = 0.02          # mismatched securities are at most this share of the sample
# of companies that announced a few days ago, at least this share already have that period's statements
FRESH_MIN = 0.9
FX_STALE_SESSIONS = 5          # every currency in use must have an FX rate within this many recent trading days
FX_JUMP = 0.15                 # an FX rate moving more than 15% in a day needs a human look

Kind = Literal["cap", "price", "dividend"]         # kind of suspect value (a dividend's day is its ex-date)
ReviewKind = Literal["cap", "price", "dividend", "split", "stock"]  # suspect values, splits that do not add up, and
                                                        # "stock": wrong = not a stock at all (a bond, a note), no longer tracked
VALUE_KINDS = ("cap", "price", "dividend")         # the kinds whose "wrong" verdicts every read leaves out (wrong_values)
REVIEW_KINDS = (*VALUE_KINDS, "split", "stock")


@dataclass(frozen=True)
class CheckResult:
    """items: the specific things that are stuck (one JSON-serializable dict each, with kind, sid, symbol, day), for a
    person to judge in ql data review; kept in jobs/checks/<day>.json. Only checks that can be judged item by item
    provide them: splits.consistent, caps.suspects, prices.suspects, dividends.suspects."""
    name: str
    level: Literal["block", "warn"]
    ok: bool
    detail: str
    items: tuple[dict, ...] = ()


def run_checks(store: Store, day: date, failed: int = 0, tracked: int = 0, restated: int = 0, *,
               reviews: "Reviews | None" = None, adjust: CheckResult | None = None,
               open_issues: int | None = None, missing: Iterable[str] = ()) -> list[CheckResult]:
    """Run all checks on the store. day: the trading day the data should be updated to.
    failed / tracked / restated: number of securities that could not be fetched in this update, number that should be
    fetched, rows found changed by FMP on refetch
    (only the update process knows these; not passed when checks run alone, and the matching checks count them as 0).
    reviews: manual review verdicts; suspect-value counts only include those not yet judged; if omitted, nothing is
    treated as judged.
    adjust: result of the adjustment check (needs FMP calls, computed by the update process and passed in, see
    compare_adjusted); if omitted this item is not produced.
    open_issues: number of open issues in jobs/issues.json (looked up and passed in by the caller); if
    omitted this item is not produced.
    missing: datasets the data source doesn't provide (quantlab/data/providers/base.py): the checks that watch them pass
    with a note saying so (a market cap derived from statement shares has its own gaps, not the source's)."""
    checks = [
        _calendar(store, day),
        _has_day(store, day),
        _coverage(store, day, tracked),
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
        _suspect_count(store, day, "dividend", reviews),
    ]
    if store.has("ff_factors"):
        checks.append(_ff_fresh(store, day))
    if adjust is not None:
        checks.append(adjust)
    if open_issues is not None:
        checks.append(CheckResult("issues.open", "warn", open_issues == 0,
                                  f"{open_issues:,} open issues in the review queue" if open_issues else "Review queue is empty"))
    checks = _split_first(checks)
    missing = set(missing)
    return [CheckResult(c.name, c.level, True, f"Skipped: the data source doesn't provide {NEEDS[c.name]}")
            if NEEDS.get(c.name) in missing else c for c in checks]


def _split_first(checks: list[CheckResult]) -> list[CheckResult]:
    """A stock whose split is waiting for a verdict is not also asked about as a suspect cap: a wrong ratio makes its
    market cap wrong too, so one problem would be judged twice. Once the split is judged (wrong: left out, and the cap
    is right again), a cap still suspect is asked about on the next run."""
    by = {c.name: c for c in checks}
    split, cap = by.get("splits.consistent"), by.get("caps.suspects")
    if split is None or cap is None or split.ok or cap.ok:
        return checks
    held = {i["sid"] for i in split.items}
    left = tuple(i for i in cap.items if i["sid"] not in held)
    if len(left) == len(cap.items):
        return checks
    fixed = (CheckResult(cap.name, cap.level, False, f"{len(left)} suspect market caps (more after the splits are judged); "
                         "judge each one: ql data review", left) if left
             else CheckResult(cap.name, cap.level, True, "Only on stocks whose split waits for a verdict"))
    return [fixed if c is cap else c for c in checks]


# the dataset each check watches, when it is one a source may lack (providers/base.py OPTIONAL)
NEEDS = {"caps.coverage": "market_caps", "fx.coverage": "fx", "fx.jumps": "fx", "statements.fresh": "earnings"}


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


def _coverage(store: Store, day: date, fetched: int = 0) -> CheckResult:
    """Securities with a price on day, against how many the update fetched (the smaller stocks are fetched only some
    days, so the previous day is no measure then); checks run alone compare with the previous trading day."""
    prev = cal.prev_session(day)
    got = store.sql("select date, count(*) as n from prices_daily where date in (?, ?) group by date", [day, prev])
    n = {d.date(): int(k) for d, k in zip(got["date"], got["n"], strict=True)}
    today = n.get(day, 0)
    if fetched:
        ok = today >= MIN_COVERAGE * fetched
        return CheckResult("prices.coverage", "block", ok,
                           f"{day}: {today:,} of the {fetched:,} securities fetched have a price ({today / fetched:.1%})")
    before = n.get(prev, 0)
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
    was recorded wrongly, or the prices are already adjusted (RMTX on 2026-11-24: FMP moved the split to 11-25
    afterwards). Block, but the update settles each one first (quantlab/data/settle.py: the split is
    left out), so it stops only when run without verdicts to keep (reviews.csv, kind = split, day = split date)."""
    bad = split_mismatches(store, day - timedelta(days=10), day, reviews=reviews)
    if bad.attrs["checked"] == 0:
        return CheckResult("splits.consistent", "block", True, "No splits in the last 10 days")
    if bad.empty:
        return CheckResult("splits.consistent", "block", True,
                           f"Splits in the last 10 days: {bad.attrs['checked']}, all moved the price by the ratio")
    names = _current_symbols(store)
    items = tuple({"kind": "split", "sid": int(r.sid), "symbol": _plain_symbol(names.get(int(r.sid))),
                   "day": f"{r.date:%Y-%m-%d}", "ratio": float(r.ratio), "close": float(r.close),
                   "prev_close": float(r.prev_close), "move": float(r.move)}
                  for r in bad.itertuples())
    listed = ", ".join(f"{x['symbol'] or '?'} (sid {x['sid']}) {x['day']}" for x in items[:8])
    return CheckResult("splits.consistent", "block", False,
                       f"{len(bad)} splits did not move the price by the ratio: {listed}. Judge each one: ql data review",
                       items)


def split_mismatches(store: Store, first: date, last: date, reviews: "Reviews | None" = None) -> pd.DataFrame:
    """Splits dated after first up to last whose raw close did not move by the ratio, leaving out those a person has
    judged (a split judged wrong is also left out of the data by the update). Columns sid, date, ratio, close,
    prev_close, move; attrs["checked"] = how many splits were looked at."""
    rows = store.sql("""
        select s.sid, s.date, s.ratio, p.close, q.close as prev_close
        from splits s
        join prices_daily p on p.sid = s.sid and p.date = s.date
        asof join prices_daily q on q.sid = s.sid and q.date < s.date
        where s.date > ? and s.date <= ?""", [first, last])
    rows = rows.assign(move=rows["close"] * rows["ratio"] / rows["prev_close"])
    bad = rows[(rows["move"] < SPLIT_RANGE[0]) | (rows["move"] > SPLIT_RANGE[1])]
    verdicts = (reviews or MemoryReviews()).verdicts("split")
    bad = bad[~_reviewed(bad, verdicts) & ~bad["sid"].isin(not_stocks(reviews or MemoryReviews()))].reset_index(drop=True)
    bad.attrs["checked"] = len(rows)
    return bad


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
        if table == "wrong_values":                  # grows and shrinks with the verdicts
            continue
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
    Without it conversion is impossible and fundamentals features would be empty."""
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
    """Unjudged suspect caps, prices or dividends (by ex-date) in the last SUSPECT_SESSIONS trading days. Block, but
    the update settles each run first (quantlab/data/settle.py: left out by default); one judged wrong is left out of
    every read."""
    first = cal.sessions_between(day - timedelta(days=30), day)[-SUSPECT_SESSIONS:][0]
    s = suspects(store, kind, reviews or MemoryReviews(), first=first, last=day)
    what = {"cap": "market caps", "price": "prices", "dividend": "dividends"}[kind]
    if s.empty:
        return CheckResult(f"{kind}s.suspects", "block", True, f"No unreviewed suspect {what} in the last {SUSPECT_SESSIONS} trading days")
    items = tuple({"kind": kind, "sid": int(r.sid), "symbol": _plain_symbol(r.symbol), "day": f"{r.date:%Y-%m-%d}",
                   "last": f"{r.last_date:%Y-%m-%d}", "days": int(r.days), "value": float(r.value), "reason": r.reason}
                  for r in s.itertuples())
    names = ", ".join(f"{r.symbol} {r.date:%m-%d}" for r in s.head(6).itertuples())
    return CheckResult(f"{kind}s.suspects", "block", False,
                       f"{len(s)} suspect {what} in the last {SUSPECT_SESSIONS} trading days: {names}. Judge each one: "
                       f"ql data review", items)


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
    """In-memory verdicts. rows: columns kind, sid, date, verdict. For tests."""
    rows: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=["kind", "sid", "date", "verdict"]))

    def verdicts(self, kind: ReviewKind) -> pd.DataFrame:
        r = self.rows[self.rows["kind"] == kind]
        return pd.DataFrame({"sid": r["sid"].astype("int64"), "date": pd.to_datetime(r["date"]),
                             "verdict": r["verdict"]}).reset_index(drop=True)

    def set(self, kind: ReviewKind, sid: int, day: date, verdict: str) -> None:
        keep = ~((self.rows["kind"] == kind) & (self.rows["sid"] == sid) & (pd.to_datetime(self.rows["date"]) == pd.Timestamp(day)))
        new = pd.DataFrame([{"kind": kind, "sid": sid, "date": pd.Timestamp(day), "verdict": verdict}])
        self.rows = pd.concat([self.rows[keep], new], ignore_index=True) if keep.any() else new


def not_stocks(reviews: Reviews) -> set[int]:
    """Securities a person marked "not a stock" (kind stock, verdict wrong; the latest verdict of each counts, so a
    later "real" undoes it). The update stops tracking them; their suspect values are no longer asked about."""
    v = reviews.verdicts("stock")
    if v.empty:
        return set()
    v = v.sort_values("date").drop_duplicates("sid", keep="last")
    return {int(s) for s in v.loc[v["verdict"] == "wrong", "sid"]}


def stocks_again(reviews: Reviews) -> set[int]:
    """Securities whose latest stock verdict is real: a person undid "not a stock"."""
    v = reviews.verdicts("stock")
    if v.empty:
        return set()
    v = v.sort_values("date").drop_duplicates("sid", keep="last")
    return {int(s) for s in v.loc[v["verdict"] == "real", "sid"]}


def wrong_values(reviews: Reviews) -> pd.DataFrame:
    """The "wrong" verdicts on values (caps, prices, dividends), as the wrong_values table (kind, sid, date): what
    DataPortal leaves out."""
    parts = []
    for kind in VALUE_KINDS:
        v = reviews.verdicts(kind)
        v = v[v["verdict"] == "wrong"]
        parts.append(pd.DataFrame({"kind": kind, "sid": v["sid"].astype("int64"), "date": pd.to_datetime(v["date"])}))
    out = pd.concat(parts, ignore_index=True).drop_duplicates(["kind", "sid", "date"])
    return out.sort_values(["kind", "sid", "date"]).reset_index(drop=True)


class StoreReviews:
    """The verdicts in the data version itself (the wrong_values table): every DataPortal applies them by default."""

    def __init__(self, table: pd.DataFrame):
        self._by_kind = {k: pd.DataFrame({"sid": g["sid"].astype("int64"), "date": pd.to_datetime(g["date"]),
                                          "verdict": "wrong"}).reset_index(drop=True)
                         for k, g in table.groupby("kind")}

    def verdicts(self, kind: ReviewKind) -> pd.DataFrame:
        return self._by_kind.get(kind, pd.DataFrame({"sid": pd.Series(dtype="int64"),
                                                     "date": pd.Series(dtype="datetime64[ns]"),
                                                     "verdict": pd.Series(dtype=object)}))


REVIEWS = "reviews.csv"                               # the verdicts, in the data directory root (quantlab/data/notes.py)
REVIEW_COLUMNS = ["kind", "sid", "day", "verdict", "set_by", "note", "set_at"]


class FileReviews:
    """Verdicts in <data>/reviews.csv (2026-12-14, replacing the data_reviews table). Each kind is read once on first use and then
    cached (verdicts do not change within a run); create a new one to re-read."""

    def __init__(self, settings):
        self.settings = settings
        self._table: pd.DataFrame | None = None
        self._lock = threading.Lock()

    def table(self) -> pd.DataFrame:
        with self._lock:
            if self._table is None:
                self._table = read_reviews(self.settings)
            return self._table

    def verdicts(self, kind: ReviewKind) -> pd.DataFrame:
        t = self.table()
        t = t[t["kind"] == kind]
        return pd.DataFrame({"sid": t["sid"].astype("int64"), "date": pd.to_datetime(t["day"]),
                             "verdict": t["verdict"].astype(object)}).reset_index(drop=True)


def read_reviews(settings) -> pd.DataFrame:
    """Every verdict (columns REVIEW_COLUMNS); empty when there is no file."""
    data = notes.read_bytes(settings, REVIEWS)
    if not data:
        return pd.DataFrame({c: pd.Series(dtype="int64" if c == "sid" else object) for c in REVIEW_COLUMNS})
    t = pd.read_csv(io.BytesIO(data), dtype={"sid": "int64"}, keep_default_na=False)
    return t[REVIEW_COLUMNS]


def flags(store: Store, kind: Kind, *, first: date | None = None, last: date | None = None) -> pd.DataFrame:
    """Suspect values found by the rules, judged or not, one row per day. This is the heavy step: it scans all prices
    and caps over the range,
    and the full history (about 20 million rows each in 2026-11) peaks at 5 GB of memory, so callers scan a recent
    window (the daily checks: SUSPECT_SESSIONS trading days).
    The result depends only on the data version and first / last; verdicts are filtered afterwards by suspects."""
    if kind == "cap":
        return _cap_flags(store, first, last)
    if kind == "price":
        return _price_flags(store, first, last)
    if kind == "dividend":
        return _dividend_flags(store, first, last)
    raise ValueError(f"kind must be cap, price or dividend, not {kind!r}")


def suspects(store: Store, kind: Kind, reviews: Reviews, *, first: date | None = None,
             last: date | None = None, flagged: pd.DataFrame | None = None) -> pd.DataFrame:
    """Suspect values not yet judged: columns sid, symbol, date, value, reason, plus last_date, days.
    Several consecutive suspect trading days form a run and give only one row: date is the first day of the run,
    last_date the last, days the number of days,
    value is the first day's value. Judged days do not count in a run. first / last: only look at this range (default
    all). Sorted by cap, largest first.
    flagged: already computed flags(store, kind, first=, last=) (cached); if given it is not recomputed."""
    if kind not in VALUE_KINDS:
        raise ValueError(f"kind must be cap, price or dividend, not {kind!r}")
    flagged = flags(store, kind, first=first, last=last) if flagged is None else flagged
    flagged = flagged[~flagged["sid"].isin(not_stocks(reviews))] if len(flagged) else flagged
    seen = reviews.verdicts(kind)
    if len(flagged) and len(seen):
        done = pd.MultiIndex.from_frame(seen[["sid", "date"]].assign(sid=seen["sid"].astype("int64"),
                                                                     date=pd.to_datetime(seen["date"])))
        flagged = flagged[~pd.MultiIndex.from_frame(flagged[["sid", "date"]].astype({"sid": "int64"})).isin(done)]
    cols = ["sid", "symbol", "date", "value", "reason", "last_date", "days"]
    if flagged.empty:
        return pd.DataFrame(columns=cols)
    f = flagged.sort_values(["sid", "rn"])
    # a dividend is one day on its own (the next one is a quarter later, not a run)
    f["run"] = np.arange(len(f)) if kind == "dividend" else (f["rn"] != f.groupby("sid")["rn"].shift() + 1).cumsum()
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
        select p.*, coalesce(s.ratio, 1.0) as ratio, st.shares_diluted,
               -- the splits since the report: FMP sometimes restates past reports' shares for a later split and
               -- sometimes not, so both readings are tried below
               coalesce((select exp(sum(ln(x.ratio))) from splits x
                         where x.sid = p.sid and x.date > st.known_date and x.date <= p.date and x.ratio > 0), 1.0)
                   as split_since
        from p
        left join splits s on s.sid = p.sid and s.date = p.date
        asof left join (select sid, known_date, shares_diluted from statements
                        where freq = 'Q' and shares_diluted > 0) st on st.sid = p.sid and st.known_date <= p.date
        where p.market_cap >= ?""", [*args, *args, LARGE])
    x = _within(x, first, last)
    if x.empty:
        return x.assign(value=[], reason=[])
    raw = x["market_cap"] / (x["shares_diluted"] * x["close"])
    adjusted = raw / x["split_since"]
    # the reading that fits better: a 4-for-1 after the report makes the unadjusted shares 4x off when FMP did not
    # restate them, and the adjusted ones 4x off when it did; only a cap out of line both ways is suspect
    shares_x = raw.where(np.abs(np.log(raw)) <= np.abs(np.log(adjusted)), adjusted)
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


def _dividend_flags(store: Store, first: date | None, last: date | None) -> pd.DataFrame:
    """Dividends at or above DIVIDEND_X of the raw close of the trading day before the ex-date. With a split on the
    ex-date the amount may be per new share, so it must also reach the close in new shares (close / ratio): a reverse
    split's post-split price is higher. A dividend with no close before it (before the stock's first price) is not
    compared. _size: the close times volume of that day, for the order of the list."""
    cond, args = [], []
    if first is not None:
        cond.append("d.ex_date >= ?")
        args.append(first)
    if last is not None:
        cond.append("d.ex_date <= ?")
        args.append(last)
    x = store.sql(f"""
        select d.sid, d.ex_date as date, d.amount, p.date as prev_date, p.close as prev_close,
               p.close * p.volume as dollar_volume, coalesce(s.ratio, 1.0) as ratio,
               row_number() over (partition by d.sid order by d.ex_date) as rn
        from (select * from dividends d where {" and ".join(cond) or "true"}) d
        asof join (select sid, date, close, volume from prices_daily where close > 0) p
             on p.sid = d.sid and p.date < d.ex_date
        left join splits s on s.sid = d.sid and s.date = d.ex_date
        order by d.sid, d.ex_date""", args)
    ratio = x["ratio"].where(x["ratio"] > 0, 1.0)
    ref = np.maximum(x["prev_close"], x["prev_close"] / ratio)
    x = x[(x["amount"] >= DIVIDEND_X * ref).to_numpy()]
    reasons = [f"dividend {r.amount:,.4g} a share is {r.amount / r.prev_close:,.1f}x the close of {r.prev_close:,.4g} "
               f"on {r.prev_date:%Y-%m-%d}, the trading day before its ex-date"
               + (f" (split {r.ratio:g} that day)" if r.ratio != 1 else "") for r in x.itertuples()]
    return x.assign(value=x["amount"], reason=reasons, _size=x["dollar_volume"].fillna(0.0)).reset_index(drop=True)


def _within(x: pd.DataFrame, first: date | None, last: date | None) -> pd.DataFrame:
    if first is not None:
        x = x[x["date"] >= pd.Timestamp(first)]
    if last is not None:
        x = x[x["date"] <= pd.Timestamp(last)]
    return x.reset_index(drop=True)


# -- Verdicts: <data>/reviews.csv --

def set_verdicts(settings, kind: ReviewKind, sid: int, days: Sequence[date], verdict: Literal["real", "wrong"], by: str,
                 note: str = "") -> int:
    """Record one verdict for each day (judging the same day again overwrites) in <data>/reviews.csv. With kind = split, day is the
    split date. Returns how many days were recorded."""
    if kind not in REVIEW_KINDS:
        raise ValueError(f"kind must be one of {', '.join(REVIEW_KINDS)}, not {kind!r}")
    if verdict not in ("real", "wrong"):
        raise ValueError(f"verdict must be real or wrong, not {verdict!r}")
    if not by:
        raise ValueError("say who made the verdict (--by)")
    t = read_reviews(settings)
    keys = {(kind, int(sid), str(d)) for d in days}
    keep = [(k, int(i), str(d)) not in keys for k, i, d in zip(t["kind"], t["sid"], t["day"], strict=True)]
    at = datetime.now(UTC).isoformat(timespec="seconds")
    new = pd.DataFrame([{"kind": kind, "sid": int(sid), "day": str(d), "verdict": verdict, "set_by": by, "note": note,
                         "set_at": at} for d in days], columns=REVIEW_COLUMNS)
    t = pd.concat([t[keep], new], ignore_index=True).sort_values(["kind", "sid", "day"])
    notes.write_bytes(settings, REVIEWS, t.to_csv(index=False).encode())
    return len(days)


def remove_verdicts(settings, kind: ReviewKind, sid: int, days: Sequence[date]) -> int:
    """Take verdicts out of <data>/reviews.csv, as if nobody had given them. Returns how many days were removed."""
    t = read_reviews(settings)
    keys = {(kind, int(sid), str(d)) for d in days}
    keep = [(k, int(i), str(d)) not in keys for k, i, d in zip(t["kind"], t["sid"], t["day"], strict=True)]
    if all(keep):
        return 0
    notes.write_bytes(settings, REVIEWS, t[keep].to_csv(index=False).encode())
    return len(keep) - sum(keep)


def set_many(settings, rows: Iterable[tuple]) -> int:
    """Record many verdicts in one write of reviews.csv: rows of (kind, sid, days, verdict, by, note). A day judged
    again is overwritten. Returns how many days were recorded."""
    t = read_reviews(settings)
    at = datetime.now(UTC).isoformat(timespec="seconds")
    new = pd.DataFrame([{"kind": k, "sid": int(sid), "day": str(d), "verdict": v, "set_by": by, "note": note, "set_at": at}
                        for k, sid, days, v, by, note in rows for d in days], columns=REVIEW_COLUMNS)
    if new.empty:
        return 0
    if not set(new["kind"]) <= set(REVIEW_KINDS) or not set(new["verdict"]) <= {"real", "wrong"}:
        raise ValueError(f"kind must be one of {', '.join(REVIEW_KINDS)}; verdict real or wrong")
    new = new.drop_duplicates(["kind", "sid", "day"], keep="last")
    keys = set(zip(new["kind"], new["sid"], new["day"], strict=True))
    keep = [(k, int(i), str(d)) not in keys for k, i, d in zip(t["kind"], t["sid"], t["day"], strict=True)]
    t = pd.concat([t[keep], new], ignore_index=True).sort_values(["kind", "sid", "day"])
    notes.write_bytes(settings, REVIEWS, t.to_csv(index=False).encode())
    return len(new)


def set_verdict_range(settings, kind: ReviewKind, sid: int, first: date, last: date, verdict: Literal["real", "wrong"],
                      by: str, note: str = "") -> int:
    """Record the same verdict for every trading day in a range (a run of consecutive suspect caps is often judged
    together). Returns the number of days recorded."""
    days = cal.sessions_between(first, last)
    return set_verdicts(settings, kind, sid, days, verdict, by, note)


# -- Check results and issues: files beside the data (jobs/, quantlab/data/notes.py) --

CHECKS_DIR = "jobs/checks"
ISSUES = "jobs/issues.json"


def record_checks(settings, day: date, checks: Iterable[CheckResult], data_version: str | None = None) -> None:
    """Add one update's check results to jobs/checks/<day>.json, and name the day in jobs/checks/last.json.
    data_version: only present if the commit succeeded."""
    rel = f"{CHECKS_DIR}/{day}.json"
    tries = notes.read_json(settings, rel, default=[])
    tries.append({"checked_at": datetime.now(UTC).isoformat(timespec="seconds"), "data_version": data_version,
                  "checks": [{"name": c.name, "level": c.level, "ok": bool(c.ok), "detail": c.detail,
                              "items": list(getattr(c, "items", ()) or ())} for c in checks]})
    notes.write_json(settings, rel, tries)
    notes.write_json(settings, f"{CHECKS_DIR}/last.json", {"day": str(day)})


def record_issues(settings, issues: Iterable[dict]) -> int:
    """Add the issues in an update report (UpdateReport.issues, or DataCheckFailed.issues) to jobs/issues.json. Returns how
    many were added. If an identical one (same kind, sid, detail) is already there and open, it is not added again: the
    pipeline retries every 30 minutes, and something like a pending split is reported again on every daily refetch."""
    known = notes.read_json(settings, ISSUES, default=[])
    seen = {(x["kind"], x.get("sid"), json.dumps(x.get("detail") or {}, sort_keys=True, default=str))
            for x in known if x["status"] == "open"}
    n = 0
    for x in issues:
        key = (x["kind"], x.get("sid"), json.dumps(x.get("detail") or {}, sort_keys=True, default=str))
        if key in seen:
            continue
        seen.add(key)
        known.append({"id": 1 + max((k["id"] for k in known), default=0), "kind": x["kind"], "sid": x.get("sid"),
                      "detail": x.get("detail") or {}, "status": "open",
                      "created_at": datetime.now(UTC).isoformat(timespec="seconds")})
        n += 1
    if n:
        notes.write_json(settings, ISSUES, known)
    return n


def open_issues(settings) -> list[dict]:
    return [x for x in notes.read_json(settings, ISSUES, default=[]) if x["status"] == "open"]


# -- Stuck: the console card and ql admin data blocked: in quantlab/data/blocked.py (plain SQL, no pandas), re-exported here --

def sids_of(store: Store, symbols: Sequence[str]) -> dict[str, int]:
    """Code (external or FMP spelling) -> sid, using the current codes. For the command line."""
    y = store.read("symbols", ["sid", "symbol_fmp", "symbol_pub"], "end_date is null")
    out = {}
    for s in symbols:
        hit = y[(y["symbol_pub"] == s) | (y["symbol_fmp"] == s)]
        if len(hit):
            out[s] = int(hit["sid"].iloc[0])
    return out
