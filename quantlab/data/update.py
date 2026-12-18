"""Daily update: bring the data store up to the close of a given trading day.

One update is a unit: everything is fetched and checked, and only the last step commits a new version. If anything fails
midway, the store stays as it was.
Calling it again is safe: if the store is already at that day, nothing happens.

Order:
  1. Securities: match today's list; new ones get ids, changed codes are updated
  2. Prices: refetch the last 5 trading days up to today (the source's later corrections and missed days come in through
  this step) for the top FULL_RANK stocks by market cap and the ETFs. The smaller ones are watched with one quote call
  per 800: one that has grown into the top FULL_RANK, a tenth of them each day in turn, and one gone from the list are
  fetched from their last price, so their history has no hole (_due)
  3. Trading calendar
  4. Splits and dividends
  5. Market cap: same as prices, for the same securities
  6. Financial statements (quarterly and annual): recently announced, overdue, and due for a recheck; FX rates
  (currencies seen in the statements)
  7. Earnings announcements and rating changes (one or two calls each for the whole market); consensus estimates and
  sectors (a rotating part of the securities)
  8. Delistings: prices stopped for 5 trading days and no longer in the list
  8.5. Fama-French factors (Ken French's site, not the source): first trading day of each week, or when the table does not exist yet. A failed
  fetch only records an issue and does not block the update
  9. Checks (including sampling 200 securities to verify adjustment). A block-level failure: no commit, raises
  DataCheckFailed. That includes a split that doesn't move the price and a suspect cap or price nobody has judged: a
  person judges them with `ql data review`, then the update runs again (2026-12-14; quarantine before)
  10. Commit

Writing check results, issues and run records is the caller's job (the daily pipeline, quantlab/jobs/daily.py).
"""
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import pandas as pd

from quantlab.core import NY
from quantlab.core.errors import DataCheckFailed, DataNotReady, QuantLabError
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data import providers, settle
from quantlab.data.ingest import (
    Context,
    current_symbols,
    delistings,
    estimates,
    french,
    fx,
    prices,
    sectors,
    securities,
    statements,
    treasury,
)
from quantlab.data.portal import DataPortal
from quantlab.data.providers import answers
from quantlab.data.providers.base import OPTIONAL, PROFILE, Provider
from quantlab.data.quality import (
    SPLIT_RANGE,
    CheckResult,
    blocking_failures,
    compare_adjusted,
    not_stocks,
    run_checks,
    stocks_again,
    wrong_values,
)
from quantlab.data.store import Store, Txn, updated_through  # noqa: F401  (re-exported: jobs/steps.py uses data_update.updated_through)

HEAL_SESSIONS = 5                  # refetch prices for this many recent trading days every day
# wait this long after the close before accepting that day's data (intraday endpoints already hold a partial "today")
SETTLE = timedelta(minutes=30)
NEW_HISTORY_DAYS = 3 * 366         # how much history to fetch for a newly appeared stock (an ETF: all of it, _new_history)
# statement recheck: each day checks 1/60 of the securities, one full pass per 60 trading days (finds restatements)
RECHECK_GROUPS = 60
# overdue and not reported: each day checks 1/5 of them, so companies that never report are not checked in vain every
# day
OVERDUE_GROUPS = 5
MIN_COVERAGE = 0.90
ADJUST_SAMPLE = 200                # how many securities to sample each day to verify adjustment
ANNUAL_LIMIT = 4                   # how many recent annual reports to fetch each time
# the source's split day within these recent trading days and the price has not jumped in proportion: do not write yet, look
# again every day
PENDING_SESSIONS = 2
# price did not jump on the day the source gave: look within this many trading days either side for the day it really jumped
REDATE_SESSIONS = 5
# Fetched in full every day: the top FULL_RANK stocks by market cap (the stock pool is the top 3,000, whose edge was
# $210M-$370M in 2025-2026; 600 more is the margin) and every ETF. A stock stays until it has been outside the top
# FULL_RANK for STAY_SESSIONS sessions; the smaller ones are watched (_due). Allen 2026-12-15: ~27% fewer calls.
FULL_RANK = 3600
STAY_SESSIONS = 20
WATCH_GROUPS = 10                  # the watched ones: a tenth of them is brought up to date each day, all within 10 days


@dataclass(frozen=True)
class UpdateReport:
    day: date                               # which trading day it was updated to
    version: str                            # data version after the commit
    rows: dict[str, int] = field(default_factory=dict)       # how many rows were written to each table this time
    checks: list[CheckResult] = field(default_factory=list)
    fmp_calls: int = 0                      # requests to the data source (the name is from when it was only FMP)
    fmp_bytes: int = 0
    # issues for a human to look at (the caller writes them to data_issues)
    issues: list[dict] = field(default_factory=list)


class _Again(Exception):
    """A split was judged wrong (or left out as not adding up): the update starts over, so that it is left out before anything
    uses it."""

    def __init__(self, reviews):
        super().__init__("again")
        self.reviews = reviews


def update(store: Store, day: date, settings: Settings, reviews=None, *, source: Provider | None = None,
           now: datetime | None = None, log=print, discover: bool = True,
           french_get: "french.Fetcher | None" = None, reuse: bool | None = None, fresh: bool = False) -> UpdateReport:
    """Bring the data up to the close of trading day day (see _update). Suspect values never stop it
    (quantlab/data/settle.py): first the history not yet swept is settled, then the suspects of the update's own checks;
    all are left out by default (ql data review lists them, optional).
    reuse: keep the source's answers for this day, so a rerun after a stop asks nothing again
    (quantlab/data/providers/answers.py); default: when the update opens its own source (FMP with your key), not with a
    source passed in. fresh: forget the answers kept for this day first (the source has fixed something)."""
    reuse = source is None if reuse is None else reuse
    if reviews is not None:
        reviews, swept = settle.sweep(settings, store, reviews, log)
        if swept.total and (updated_through(store) or date.min) >= day:     # no update follows to apply them
            settle.commit(store, reviews)
    kept = answers.for_day(store.root, day, fresh) if reuse else None
    if kept is not None and len(kept):
        log(f"Reusing {len(kept):,} answers kept from an earlier try at {day} (ql data update --fresh to ask again)")
    try:
        for _ in range(2):
            try:
                report = _update(store, day, settings, reviews, source=source, now=now, log=log, discover=discover,
                                 french_get=french_get, kept=kept)
                break
            except _Again as again:                # the split it judged wrong is now left out
                reviews = again.reviews
        else:
            report = _update(store, day, settings, reviews, source=source, now=now, log=log, discover=discover,
                             french_get=french_get, ask=False, kept=kept)
    except DataNotReady:                           # its answers hold no data for the day: ask again next time
        if kept is not None:
            kept.drop()
        raise
    if kept is not None:                           # committed (or already there): nothing to rerun
        kept.drop()
    return report


def _update(store: Store, day: date, settings: Settings, reviews=None, *, source: Provider | None = None,
            now: datetime | None = None, log=print, discover: bool = True,
            french_get: "french.Fetcher | None" = None, ask: bool = True, kept=None) -> UpdateReport:
    """Bring the data up to the close of trading day day.
    Success: commit a new version and return the report.
    The source does not have day's closing data yet (or day has not closed): raise DataNotReady, no commit.
    Block-level check fails: raise DataCheckFailed (with the check results), no commit.
    store is already updated to day or later: do nothing, return the report of the current version.
    reviews: manual review verdicts (quality.Reviews); suspect-value warnings only count those not yet judged. source:
    where the data comes from (default: FMP with settings' key); source, now: pass fakes in tests.
    discover=False: do not match against the whole-market list, only update securities already in the store (for trial
    stores with only some securities).
    french_get: function that downloads the Fama-French files. If not passed: with the default source (source not
    passed) it really downloads; with a source passed in it does not fetch, so tests do not touch the network."""
    done = updated_through(store)
    if done is None:
        raise QuantLabError("The data store is empty. Do the first load first (quantlab.data.load.load)")
    if done >= day:
        return UpdateReport(done, store.version)
    if not cal.is_session(day):
        raise QuantLabError(f"{day} is not a trading day")
    now = (now or datetime.now(NY)).astimezone(NY)
    settled = datetime.combine(day, cal.close_time(day), NY) + SETTLE
    if now < settled:
        raise DataNotReady(f"Closing data for {day} is fetched only after {settled:%H:%M} New York time (now {now:%m-%d %H:%M})")

    txn = store.begin(note=f"Daily update {day}")
    own = source is None
    source = source or providers.connect(settings)
    recorder = Recorder(source.name)
    source.set_recorder(recorder)
    source.set_progress(log)
    source.set_answers(kept)
    if french_get is None and own:
        french_get = french.download
    ctx = Context(store=store, txn=txn, source=source, day=day, log=log)
    try:
        before = set(ctx.read("securities", ["sid"])["sid"])
        listed = securities.run(ctx, prev_day=done) if discover else None
        sec, sym = _drop_not_stocks(ctx, ctx.read("securities"), reviews), ctx.read("symbols")
        symbols = tracked_symbols(sec, sym)
        new_sids = set(sec["sid"]) - before

        # prices
        first = cal.sessions_between(done - timedelta(days=20), done)[-HEAL_SESSIONS:][0]
        etfs = set(sec.loc[sec["security_type"] == "etf", "sid"])
        regular, catch_up, since = _due(ctx, symbols, etfs | new_sids, done, first, listed)
        fetched = {**regular, **catch_up}
        px, failed = source.prices(regular, first, day)
        if catch_up:
            more, failed_more = source.prices(catch_up, since, day)
            px, failed = pd.concat([px, more], ignore_index=True), failed + failed_more
        new_symbols = {s: sid for s, sid in symbols.items() if sid in new_sids}
        new_history = _new_history(store, sec, new_symbols, day)
        for part, since in new_history:
            history, _ = source.prices(part, since, day)
            px = pd.concat([history, px], ignore_index=True).drop_duplicates(["sid", "date"], keep="last")
        ctx.failed += failed
        _require_day(px, fetched, day, done)
        old = store.read("prices_daily", ["sid", "date", "close"], "date >= ? and date <= ?", [first, done])
        restated = prices.restated(old, px)
        ctx.write("prices_daily", px)
        log(f"Prices: {len(fetched):,} securities, {first} to {day}, {len(px):,} rows; {len(failed)} could not be fetched")

        # trading calendar
        spy = symbols["SPY"]
        sessions = sorted(d.date() for d in px.loc[(px["sid"] == spy) & (px["date"] > pd.Timestamp(done)), "date"])
        ctx.write("calendar", pd.DataFrame({"date": sessions, "is_half_day": [cal.is_half_day(d) for d in sessions]}))

        # new securities: they "exist" from the first day with a price
        if new_sids:
            first_price = px[px["sid"].isin(new_sids)].groupby("sid")["date"].min()
            sec_fix, sym_fix = securities.set_first_dates(sec, sym, first_price)
            ctx.write("securities", sec_fix)
            txn.write("symbols", sym_fix)

        # splits and dividends
        splits, dividends = source.recent_actions(fetched, min(first, since) - timedelta(days=7), day)
        for part, since in new_history:
            s2, d2 = source.actions(part, since, day)
            splits, dividends = _stack(splits, s2), _stack(dividends, d2)
        splits = splits.drop_duplicates(["sid", "date"])
        if len(splits):
            have = store.read("splits", ["sid", "date", "ratio"])
            near = store.read("prices_daily", ["sid", "date", "close"],
                              "date >= ? and sid in (select unnest(?::integer[]))",
                              [splits["date"].min() - timedelta(days=30), sorted(int(x) for x in splits["sid"].unique())])
            closes = pd.concat([near, px[["sid", "date", "close"]]]).drop_duplicates(["sid", "date"], keep="last")
            sessions = cal.sessions_between(splits["date"].min().date() - timedelta(days=30), day)
            splits, notes = settle_splits(splits, have, closes, sessions)
            for n in notes:
                ctx.issue(n.pop("kind"), n.pop("sid"), **n)
                log(f"Splits: {ctx.issues[-1]}")
        ctx.write("splits", splits)
        ctx.write("dividends", dividends.drop_duplicates(["sid", "ex_date"]))
        _drop_wrong_splits(ctx, reviews)
        _restore_real_splits(ctx, reviews)

        # Market cap: like prices, refetch the last few trading days up to today for all tracked securities (the same
        # history the loader uses).
        old_symbols = {s: sid for s, sid in regular.items() if sid not in new_sids}
        caps = source.market_caps(old_symbols, first, day)
        if catch_up:
            caps = _stack(caps, source.market_caps(catch_up, since, day))
        for part, since in new_history:
            caps = _stack(caps, source.market_caps(part, since, day))
        caps = caps.drop_duplicates(["sid", "date"], keep="last")
        derive_caps = "market_caps" not in source.datasets
        if not derive_caps:
            ctx.write("market_cap", prices.cap_rows(caps, px, ctx.read("splits"), _last_shares(store, min(first, since))))

        # statements
        companies = {s: sid for s, sid in symbols.items() if sid not in etfs}
        new_companies = {s: sid for s, sid in new_symbols.items() if sid not in etfs}
        announcements = source.earnings_between(companies, done - timedelta(days=10), day)
        recent = announcements[announcements["announce_date"] >= pd.Timestamp(done - timedelta(days=3))]
        symbol_of = {sid: s for s, sid in companies.items()}
        announced = {symbol_of[sid] for sid in recent["sid"]}
        todo = _statements_due(ctx, companies, new_sids, done, announced)
        if todo:
            fresh, failed_statements = source.statements(todo)
            annual, failed_annual = source.statements(todo, "A", ANNUAL_LIMIT)
            fresh = _stack(fresh, annual)
            existing = ctx.read("statements", where="sid in (select unnest(?::integer[]))", params=[list(todo.values())])
            ctx.write("statements", statements.merge_versions(existing, fresh, day))
            log(f"Statements: checked {len(todo):,} securities, wrote {ctx.rows.get('statements', 0):,} rows; "
                f"{len(set(failed_statements) | set(failed_annual))} could not be fetched")

        if derive_caps:             # the source has no market caps: the statements' shares x the close, after today's filings
            shares = prices.statement_shares(ctx.read("statements", where="sid in (select unnest(?::integer[]))",
                                                      params=[list(fetched.values())]), ctx.read("splits"))
            seed = _stack(_last_shares(store, min(first, since)), shares)
            ctx.write("market_cap", prices.cap_rows(caps, px, ctx.read("splits"), seed))

        # FX: currencies seen in the statements; like prices, refetch the last few trading days; newly seen currencies
        # fetch the full history
        _fx(ctx, first)
        _treasury(ctx, first)

        # earnings announcements, rating changes, consensus estimates, sectors
        _events(ctx, companies, new_companies, announcements, done)
        _sectors(ctx, companies, sec, new_sids)

        # delistings
        if listed is not None:
            _delistings(ctx, fetched, listed)

        # Fama-French factors
        if french_get is not None:
            _french(ctx, french_get, done)

        # checks, commit
        adjust = _adjust_check(ctx, txn.preview(), fetched, day)
        # checks, commit
        checks = run_checks(txn.preview(), day, failed=len(failed), tracked=len(fetched), restated=restated,
                            reviews=reviews, adjust=adjust, missing=OPTIONAL - source.datasets)
        suspect = [dict(i) for c in checks if not c.ok and c.name in settle.CHECKS for i in c.items]
        if suspect and reviews is not None and ask:         # left out by default: never a stop
            reviews, decided = settle.settle(settings, reviews, suspect)
            for d in decided:
                log(f"Left out: {d.symbol or d.sid} {'stock, for its split' if d.kind == 'split' else d.kind} "
                    f"{d.first} ({d.why})")
            if any(d.kind == "split" for d in decided):
                raise _Again(reviews)               # the split is left out before anything uses it
            checks = run_checks(txn.preview(), day, failed=len(failed), tracked=len(fetched), restated=restated,
                                reviews=reviews, adjust=adjust, missing=OPTIONAL - source.datasets)
        if blocking_failures(checks):                       # nothing is committed
            raise DataCheckFailed(checks, ctx.issues)
        if store.has("quarantine"):                         # the list of 2026-12-01 to 12-14: nothing reads it any more
            txn.drop("quarantine")
        if reviews is not None:                             # verdicts travel with the data: every DataPortal blanks these
            wrong = wrong_values(reviews)
            if len(wrong) or store.has("wrong_values"):
                txn.write("wrong_values", wrong)
        recorder.flush(txn)
        version = txn.commit()
    except BaseException:
        txn.abort()
        raise
    finally:
        if own:
            source.close()
    return UpdateReport(day, version, dict(ctx.rows), checks, source.calls, source.bytes, list(ctx.issues))


def _drop_wrong_splits(ctx: Context, reviews) -> None:
    """Leave out the splits judged wrong (by a person, or left out as not adding up: settle.py): the prices are then
    adjusted as if the split never happened. Rewrites the table only when one of them is in it."""
    if reviews is None:
        return
    have = ctx.read("splits")
    kept = settle.without_wrong_splits(have, reviews)
    if len(kept) < len(have):
        ctx.txn.write("splits", kept)
        ctx.log(f"Splits: left out {len(have) - len(kept)} judged wrong")


def _restore_real_splits(ctx: Context, reviews) -> None:
    """A split left out that a person then judged real (ql data review) is fetched again from the source and written
    back: the splits table no longer has it, and an old one is outside what the update fetches."""
    if reviews is None:
        return
    real = reviews.verdicts("split")
    real = real[real["verdict"] == "real"]
    if real.empty:
        return
    have = ctx.read("splits", ["sid", "date"])
    have = set(zip(have["sid"].astype(int), pd.to_datetime(have["date"]), strict=True))
    missing = [(int(r.sid), pd.Timestamp(r.date)) for r in real.itertuples() if (int(r.sid), pd.Timestamp(r.date)) not in have]
    if not missing:
        return
    names = {int(sid): s for s, sid in current_symbols(ctx.read("symbols")).items()}
    want = {names[sid]: sid for sid, _ in missing if sid in names}
    if not want:
        return
    first, last = min(d for _, d in missing).date(), max(d for _, d in missing).date()
    got, _ = ctx.source.recent_actions(want, first - timedelta(days=3), last + timedelta(days=3))
    if got.empty:
        return
    back = got[[(int(s), pd.Timestamp(d)) in set(missing) for s, d in zip(got["sid"], got["date"], strict=True)]]
    if len(back):
        ctx.write("splits", back)
        ctx.log(f"Splits: {len(back)} judged real in ql data review written back")


def settle_splits(splits: pd.DataFrame, have: pd.DataFrame, closes: pd.DataFrame,
                  sessions: list[date]) -> tuple[pd.DataFrame, list[dict]]:
    """Splits fetched this time -> (splits to write, issues to record). Pure function.

    A source sometimes records a split on the announcement date or an expected date, and it takes effect a day or two later
    (SOS on 2026-11-19: recorded as 20-for-1 that day, price did not jump).
    Writing it as is would make adjustment wrong for all earlier prices by one ratio, and the check splits.consistent
    would stop the update. So:
    - Already in the store (same day, or the same ratio within REDATE_SESSIONS trading days either side, i.e. re-dated
      earlier): keep the store's, do not write again.
    - Price jumped in proportion on the day the source gave: write as is.
    - Did not jump: look within REDATE_SESSIONS trading days either side for the day it did jump; if found, write it on
      that day and record split_redated;
      if not found and the source's day is within the last PENDING_SESSIONS trading days: do not write yet, record
      split_pending (look again on each daily refetch);
      if not found and the day is earlier: write as is; splits.consistent stops the update and a person judges it.
    splits: sid, date, ratio, known_date. have: splits in the store (sid, date, ratio).
    closes: raw closes of these securities (sid, date, close), covering the days around the splits. sessions: trading
    days (ascending), up to today."""
    pos = {pd.Timestamp(d): i for i, d in enumerate(sessions)}
    recent = {pd.Timestamp(d) for d in sessions[-PENDING_SESSIONS:]}
    have = have.assign(date=pd.to_datetime(have["date"]))
    by_sid = {sid: g.set_index("date")["close"].sort_index() for sid, g in closes.groupby("sid")}
    keep, notes = [], []
    for r in splits.itertuples(index=False):
        when = pd.Timestamp(r.date)
        mine = have[have["sid"] == r.sid]
        if (mine["date"] == when).any():
            continue
        i = pos.get(when)
        if i is not None and any(abs(x.ratio / r.ratio - 1) < 1e-6 and x.date in pos and abs(pos[x.date] - i) <= REDATE_SESSIONS
                                 for x in mine.itertuples(index=False)):
            continue
        c = by_sid.get(r.sid)
        if i is None or _jumps(c, when, r.ratio, SPLIT_RANGE):
            keep.append(r._asdict())
            continue
        lo, hi = max(0, i - REDATE_SESSIONS), min(len(sessions) - 1, i + REDATE_SESSIONS)
        hits = [pd.Timestamp(sessions[k]) for k in range(lo, hi + 1) if _jumps(c, pd.Timestamp(sessions[k]), r.ratio, SPLIT_RANGE)]
        if hits:
            d = min(hits, key=lambda x: abs(pos[x] - i))
            keep.append({**r._asdict(), "date": d, "known_date": d})
            notes.append({"kind": "split_redated", "sid": int(r.sid), "fmp_date": str(when.date()), "date": str(d.date()),
                          "ratio": float(r.ratio)})
        elif when in recent:
            notes.append({"kind": "split_pending", "sid": int(r.sid), "fmp_date": str(when.date()), "ratio": float(r.ratio)})
        else:
            keep.append(r._asdict())
    out = pd.DataFrame(keep, columns=splits.columns)
    return out.drop_duplicates(["sid", "date"]).reset_index(drop=True), notes


def _jumps(closes: pd.Series | None, d: pd.Timestamp, ratio: float, ok: tuple[float, float]) -> bool:
    """Whether this day's raw close x ratio / the close of the previous day with a price falls within the ok range."""
    if closes is None or d not in closes.index:
        return False
    prev = closes[closes.index < d]
    return not prev.empty and ok[0] <= closes[d] * ratio / prev.iloc[-1] <= ok[1]


def tracked_symbols(securities_df: pd.DataFrame, symbols_df: pd.DataFrame) -> dict[str, int]:
    """Securities to fetch data for: the source's code -> sid. Common stocks (excluding ADRs) and ETFs that are not yet delisted."""
    alive = securities.tracked(securities_df)
    alive = alive[alive["last_date"].isna()]
    current = current_symbols(symbols_df)
    current = current[current.isin(alive["sid"])]
    return {str(s): int(sid) for s, sid in current.items()}


def _drop_not_stocks(ctx: Context, sec: pd.DataFrame, reviews) -> pd.DataFrame:
    """Securities a person marked not a stock in ql data review become security_type other: registered, no longer
    fetched or in any stock pool (like preferreds and warrants). One a person put back (a later stock verdict real) is
    classified again from its symbol and name."""
    if reviews is None:
        return sec
    gone, again = not_stocks(reviews), stocks_again(reviews)
    fix = sec[sec["sid"].isin(gone) & (sec["security_type"] != "other")]
    if len(fix):
        ctx.write("securities", fix.assign(security_type="other"))
        ctx.log(f"Securities: {len(fix)} marked not a stock in ql data review, no longer tracked")
    back = sec[sec["sid"].isin(again) & (sec["security_type"] == "other")]
    if len(back):
        names = current_symbols(ctx.read("symbols"))
        symbol = {int(sid): s for s, sid in names.items()}
        kinds = [securities.classify(symbol.get(int(r.sid), ""), r.name, False, False, bool(r.is_adr))[0]
                 for r in back.itertuples()]
        back = back.assign(security_type=kinds)
        back = back[back["security_type"] != "other"]
        if len(back):
            ctx.write("securities", back)
            ctx.log(f"Securities: {len(back)} put back in ql data review, tracked again")
    return ctx.read("securities") if len(fix) or len(back) else sec


def _due(ctx: Context, symbols: dict[str, int], always: set[int], done: date, first: date,
         listed: set[str] | None) -> tuple[dict[str, int], dict[str, int], date]:
    """Who is fetched today: (regular, catch_up, since). regular: fetched first..today as always, the top FULL_RANK by
    market cap on any of the last STAY_SESSIONS sessions, plus always (ETFs, new securities). catch_up: watched ones
    fetched since..today (since = the earliest last price among them), so the days they were not fetched are filled:
    one whose quoted cap today reaches the top FULL_RANK line, the tenth whose turn it is, and one no longer in the
    list (so a delisting gets its true last day). A source without quotes, or a store with no more than FULL_RANK
    securities: everything is regular."""
    store = ctx.store
    tracked = sorted(symbols.values())
    if len(tracked) <= FULL_RANK:
        return dict(symbols), {}, first
    recent = cal.sessions_between(done - timedelta(days=2 * STAY_SESSIONS + 10), done)[-STAY_SESSIONS:]
    ranks = store.sql("""
        select sid, date, market_cap, rank() over (partition by date order by market_cap desc) as rk
        from market_cap where date >= ? and date <= ? and market_cap > 0 and sid in (select unnest(?::integer[]))""",
                      [recent[0], done, tracked])
    top = set(ranks.loc[ranks["rk"] <= FULL_RANK, "sid"]) | always
    watched = {s: sid for s, sid in symbols.items() if sid not in top}
    if not watched:
        return dict(symbols), {}, first
    quotes = ctx.source.quotes(watched)
    if quotes is None:
        return dict(symbols), {}, first
    today = ranks[ranks["date"] == pd.Timestamp(done)].sort_values("rk")
    line = float(today["market_cap"].iloc[FULL_RANK - 1]) if len(today) >= FULL_RANK else 0.0
    grown = set(quotes.loc[quotes["market_cap"] >= line, "sid"])
    turn = _turn(ctx.day) % WATCH_GROUPS
    gone = {sid for s, sid in watched.items() if listed is not None and s not in listed}
    pick = {s: sid for s, sid in watched.items() if sid in grown or sid in gone or sid % WATCH_GROUPS == turn}
    last = store.sql("select sid, max(date) as last from prices_daily where sid in (select unnest(?::integer[])) "
                     "group by sid", [sorted(pick.values())]) if pick else pd.DataFrame(columns=["sid", "last"])
    since = min([first, *(d.date() for d in last["last"])])
    since = max(since, ctx.day - timedelta(days=NEW_HISTORY_DAYS))
    ctx.log(f"Watching {len(watched):,} smaller stocks: {len(grown):,} grew into the top {FULL_RANK:,}, "
            f"{len(pick):,} brought up to date from {since}")
    return {s: sid for s, sid in symbols.items() if sid in top}, pick, since


def _new_history(store: Store, sec: pd.DataFrame, new_symbols: dict[str, int], day: date) -> list[tuple[dict[str, int], date]]:
    """How far back to fetch newly appeared securities: [(codes, first day)]. A stock: NEW_HISTORY_DAYS. An ETF: from the
    first day of the trading calendar, because ETFs are named by hand (ingest.ETFS) to be backtested over the whole
    history."""
    etfs = set(sec.loc[sec["security_type"] == "etf", "sid"])
    stocks = {s: sid for s, sid in new_symbols.items() if sid not in etfs}
    funds = {s: sid for s, sid in new_symbols.items() if sid in etfs}
    out = []
    if stocks:
        out.append((stocks, day - timedelta(days=NEW_HISTORY_DAYS)))
    if funds:
        out.append((funds, date.fromisoformat(store.info("calendar")["min_date"])))
    return out


def _require_day(px: pd.DataFrame, symbols: dict[str, int], day: date, done: date) -> None:
    """Whether the source has data for day: SPY has this day, and the number of securities with a price that day is at least
    90% of the previous trading day."""
    if "SPY" not in symbols:
        raise QuantLabError("The data store has no SPY (the benchmark ETF should be created by the first load)")
    by_day = px.groupby("date")["sid"].nunique()
    today, prev = int(by_day.get(pd.Timestamp(day), 0)), int(by_day.get(pd.Timestamp(done), 0))
    has_spy = ((px["sid"] == symbols["SPY"]) & (px["date"] == pd.Timestamp(day))).any()
    if not has_spy or today < MIN_COVERAGE * prev:
        raise DataNotReady(f"The data source does not have closing data for {day} yet (SPY {'has it' if has_spy else 'missing'}; "
                           f"{today:,} securities with prices, {prev:,} on the previous trading day)")


def _last_shares(store: Store, done: date) -> pd.DataFrame:
    """Last known share count for each security up to done: columns sid, date, shares. Looks back only 30 days."""
    return store.sql("""
        select sid, date, shares from (
            select sid, date, shares, row_number() over (partition by sid order by date desc) as rn
            from market_cap where date <= ? and date >= ?::date - 30 and shares is not null
        ) where rn = 1""", [done, done])


def _statements_due(ctx: Context, companies: dict[str, int], new_sids: set, done: date, announced: set[str]) -> dict[str, int]:
    """Which securities to check statements for today: recently announced, overdue (rotating), due for a recheck, newly
    appeared. Benchmark ETFs are not checked."""
    turn = _turn(ctx.day)
    have = ctx.read("statements", ["sid", "freq", "period_end"])
    late = set(statements.overdue(have, list(companies.values()), ctx.day))
    due = {}
    for symbol, sid in companies.items():
        if (symbol in announced or sid in new_sids or sid % RECHECK_GROUPS == turn % RECHECK_GROUPS
                or (sid in late and sid % OVERDUE_GROUPS == turn % OVERDUE_GROUPS)):
            due[symbol] = sid
    return due


def _stack(*frames: pd.DataFrame) -> pd.DataFrame:
    """Concatenate several tables with the same columns, skipping empty ones (pandas changes column types when
    concatenating empty tables)."""
    full = [f for f in frames if len(f)]
    return pd.concat(full, ignore_index=True) if full else frames[0]


def _turn(day: date) -> int:
    """A sequence number that increases with trading days; the rotating items are grouped by it."""
    return len(cal.sessions_between(date(2020, 1, 1), day))


def _fx(ctx: Context, first: date) -> None:
    """Currencies seen in the statements (excluding USD): those with FX already refetch first..today; those without
    fetch everything from FX_START."""
    used = fx.used_currencies(ctx.read("statements", ["currency"]))
    if not used or "fx" not in ctx.source.datasets:
        return
    have = set(ctx.read("fx_daily", ["currency"])["currency"])
    old, new = [c for c in used if c in have], [c for c in used if c not in have]
    rows, failed = ctx.source.fx(old, first, ctx.day) if old else (pd.DataFrame(columns=fx.COLUMNS), [])
    if new:
        more, failed_new = ctx.source.fx(new, fx.FX_START, ctx.day)
        rows, failed = _stack(rows, more), failed + failed_new
    ctx.write("fx_daily", rows)
    for c in failed:
        ctx.issue("fx_missing", None, currency=c)
    ctx.log(f"FX: {len(used)} currencies, wrote {len(rows):,} rows" + (f"; new currencies {', '.join(new)}" if new else "")
            + (f"; could not fetch {', '.join(failed)}" if failed else ""))


def _treasury(ctx: Context, first: date) -> None:
    """Treasury yields: refetch first..today, or everything from the store's first trading day when the table is empty."""
    if "treasury" not in ctx.source.datasets:
        return
    have = len(ctx.read("treasury_daily", ["date"]))
    lo = first if have else treasury.start(ctx.read("calendar", ["date"]), first)
    rows, failed = ctx.source.treasury(lo, ctx.day)
    ctx.write("treasury_daily", rows)
    for w in failed:
        ctx.issue("treasury_missing", None, window=w)
    ctx.log(f"Treasury yields: wrote {len(rows):,} rows from {lo}" + (f"; could not fetch {', '.join(failed)}" if failed else ""))


def _french(ctx: Context, get, done: date) -> None:
    """Fetch Fama-French once on the first trading day of each week (or when the table does not exist yet). Website
    error or format change: record issue ff_fetch_failed, do not block the daily update."""
    if not french.due(ctx.day, done, ctx.txn.preview().has("ff_factors")):
        return
    try:
        french.ingest(ctx, get)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
        ctx.issue("ff_fetch_failed", None, error=f"{type(e).__name__}: {e}")
        ctx.log(f"Fama-French: could not fetch ({type(e).__name__}: {e}), skipped this time")


def _events(ctx: Context, companies: dict[str, int], new_companies: dict[str, int], announcements: pd.DataFrame,
            done: date) -> None:
    """Earnings announcements (one calendar call), rating changes (page through the latest news), consensus estimates
    (rotating 1/10). New securities get the announcement and rating history filled in."""
    source, day = ctx.source, ctx.day
    lacking = [d for d in ("earnings", "ratings", "estimates") if d not in source.datasets]
    if lacking:
        ctx.log(f"Not provided by {source.title}: {', '.join(lacking)}")
    earn = announcements
    rates = source.ratings_since(companies, done - timedelta(days=3))
    if new_companies:
        h, _ = source.earnings(new_companies)
        r, _ = source.ratings(new_companies)
        earn, rates = _stack(earn, h), _stack(rates, r)
    ctx.write("earnings", earn.drop_duplicates(["sid", "announce_date"], keep="last"))
    ctx.write("ratings", rates.drop_duplicates(["sid", "date", "firm"], keep="last"))
    due = set(estimates.due(sorted(companies.values()), _turn(day))) | set(new_companies.values())
    est, failed = source.estimates({s: sid for s, sid in companies.items() if sid in due}, day)
    ctx.write("estimates", est)
    ctx.log(f"Earnings {len(earn):,} rows, analyst ratings {len(rates):,} rows, estimates {len(est):,} rows for {len(due):,} securities"
            + (f" ({len(failed)} could not be fetched)" if failed else ""))


def _sectors(ctx: Context, companies: dict[str, int], sec: pd.DataFrame, new_sids: set) -> None:
    """Sectors: rotate through the profiles of 1/20 of the securities, plus new securities; write only those that
    changed."""
    known = ctx.profiles if ctx.profiles is not None else pd.DataFrame(columns=[*PROFILE, "sid"])
    # new securities' profiles were already fetched when matching the list
    known = known[known["sid"].isin(new_sids)]
    due = set(sectors.due(sorted(companies.values()), _turn(ctx.day))) - set(known["sid"])
    todo = {s: sid for s, sid in companies.items() if sid in due}
    p = ctx.source.profiles(list(todo)) if todo else known.iloc[:0]
    p = pd.concat([f for f in (p.assign(sid=p["symbol"].map(todo)), known) if len(f)] or [known], ignore_index=True)
    if p.empty:
        return
    existing = ctx.read("sectors", where="sid in (select unnest(?::integer[]))", params=[list(todo.values())])
    first = pd.to_datetime(sec.set_index("sid")["first_date"])
    ctx.write("sectors", sectors.sector_rows(p, existing, first, ctx.day))


def _delistings(ctx: Context, symbols: dict[str, int], listed: set[str]) -> None:
    """Prices stopped for 5 trading days and no longer in today's list: write last_date and delistings. Securities that
    only had prices stop get an issue recorded."""
    day = ctx.day
    sessions = cal.sessions_between(day - timedelta(days=30), day)
    tracked = list(symbols.values())
    last = ctx.read("prices_daily", ["sid", "date"], "date >= ?", [day - timedelta(days=60)]).groupby("sid")["date"].max()
    last = last[last.index.isin(tracked)]
    quiet = [sid for sid in tracked if sid not in last.index]
    if quiet:                    # no price for 60+ days: find their last one further back, or they are never flagged (#369)
        older = ctx.read("prices_daily", ["sid", "date"], "sid in (select unnest(?::integer[]))", [quiet])
        last = pd.concat([last, older.groupby("sid")["date"].max()])
    gone = delistings.stale(last, sessions)
    if not gone:
        return
    symbol_of = {sid: s for s, sid in symbols.items()}
    still = [sid for sid in gone if symbol_of[sid] in listed]
    for sid in still:
        ctx.issue("price_gap", sid, symbol=symbol_of[sid], last_price=str(last[sid].date()))
    dead = [sid for sid in gone if symbol_of[sid] not in listed]
    if not dead:
        return
    # about half a year before each one's last price (kind_of looks at the last 6 months), however long ago that was
    px = ctx.read("prices_daily", ["sid", "date", "close"], "sid in (select unnest(?::integer[])) and date >= ?",
                  [dead, last[dead].min().date() - timedelta(days=270)])
    rows = delistings.delisting_rows(dead, px)
    sec = ctx.read("securities", where="sid in (select unnest(?::integer[]))", params=[dead])
    sec = sec.merge(rows[["sid", "last_date"]].rename(columns={"last_date": "_last"}), on="sid")
    ctx.write("securities", sec.assign(last_date=sec.pop("_last")))
    ctx.write("delistings", rows)
    for r in rows.itertuples(index=False):
        ctx.issue("delisted", int(r.sid), symbol=symbol_of[r.sid], last_date=str(r.last_date.date()), how=r.kind)
    ctx.log(f"Delistings: {len(rows)} ({', '.join(symbol_of[s] for s in rows['sid'][:8])})")


def _adjust_check(ctx: Context, staged: Store, symbols: dict[str, int], day: date) -> CheckResult | None:
    """Sample ADJUST_SAMPLE securities and compare daily returns from our own full-adjusted computation (DataPortal)
    with daily returns from the source's own adjusted closes (a source without them: no check)."""
    sids = sorted(symbols.values())
    if not sids or "adjusted" not in ctx.source.datasets:
        return None
    start = _turn(day) * 7919 % len(sids)                        # a different batch each day, deterministic
    sample = [sids[(start + i * max(1, len(sids) // ADJUST_SAMPLE)) % len(sids)] for i in range(min(ADJUST_SAMPLE, len(sids)))]
    sample = sorted(set(sample))
    symbol_of = {sid: s for s, sid in symbols.items()}
    first = cal.sessions_between(day - timedelta(days=45), day)[-21:][0]
    closes = ctx.source.adjusted({symbol_of[sid]: sid for sid in sample}, first, day)
    if closes.empty:
        return None
    closes = closes.sort_values(["sid", "date"])
    closes["close"] = closes.groupby("sid")["close"].ffill()            # a blank close: the return runs from the last one
    theirs = closes.assign(ret=closes.groupby("sid")["close"].pct_change(fill_method=None))[["sid", "date", "ret"]]
    own = DataPortal(staged).prices(sample, ("close",), first=first, last=day, adjust="total").reset_index()
    own = own.sort_values(["sid", "date"])
    own["ret"] = own.groupby("sid")["close"].pct_change(fill_method=None)   # a value judged wrong is blank: no return across it
    return compare_adjusted(own[["sid", "date", "ret"]], theirs, len(sample))


class Recorder:
    """Collect every successful response of this update and write them as archive files per endpoint before committing.
    Dropped together if the update is abandoned."""

    def __init__(self, source: str = "fmp"):
        self.source = source                # the folder under raw/ the responses go to
        self._by_endpoint: dict[str, list[dict]] = {}

    def __call__(self, endpoint: str, params: dict, data) -> None:
        self._by_endpoint.setdefault(endpoint, []).append({"params": params, "data": data})

    def flush(self, txn: Txn) -> None:
        for endpoint, lines in self._by_endpoint.items():
            txn.raw(endpoint, lines, source=self.source)
        self._by_endpoint = {}

    @property
    def pending(self) -> bool:
        """Responses collected since the last flush."""
        return bool(self._by_endpoint)

    def archive(self, store: Store, note: str, since: str) -> Store:
        """Commit what is pending on its own (a version with raw files and no table change), for responses a run
        fetched after its last commit. Only if the run committed something since version since: a run that changes
        nothing leaves the version as it was. Returns the store to go on with."""
        if not self.pending or store.version == since:
            return store
        txn = store.begin(note)
        try:
            self.flush(txn)
            return Store(store.root, txn.commit())
        except BaseException:
            txn.abort()
            raise
