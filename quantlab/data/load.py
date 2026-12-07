"""First load and history backfill: load a stretch of history into the store in one go.

It uses the same ingesters as the daily update, only batched by securities and with a range of history:
  1. Securities: take today's list and issue ids to codes not yet there (one profile per code)
  2. Batches (200 at a time by default), one transaction and one commit per batch: prices, splits and dividends, market
  cap, quarterly statements
  3. Trading calendar: the days SPY has prices

It can resume after an interruption: after each batch commits, the securities finished are recorded in <data
dir>/raw/_load.json, and a rerun skips them.
When the load range is extended backwards (e.g. load 3 years first, backfill to 2006 later), changing first reloads all
securities.

In the loaded history, all statements are version 1 and known_date comes from the receipt time FMP gives now:
restatements cannot be seen. This is a known bias.
"""
import json
from datetime import date, datetime

import pandas as pd

from quantlab.core import NY
from quantlab.core.errors import QuantLabError
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient, FmpError, chunks
from quantlab.data.ingest import BENCHMARKS, Context, current_symbols, fx, prices, securities, statements
from quantlab.data.store import Store
from quantlab.data.update import SETTLE, Recorder, tracked_symbols

BATCH = 200
# EXTRA_QUARTERS = 12              # earnings stability needs 8 quarters and SUE needs 12: statements are needed before
# the start of the load range too
EXTRA_QUARTERS = 12
# MAX_BATCH_FAILURES = 0.2         # more than this share of a batch cannot be fetched: not a problem of individual
# codes, stop
MAX_BATCH_FAILURES = 0.2


def last_settled_session(now: datetime | None = None) -> date:
    """The last trading day for which closing data can safely be fetched now."""
    now = (now or datetime.now(NY)).astimezone(NY)
    d = now.date()
    if cal.is_session(d) and now >= datetime.combine(d, cal.close_time(d), NY) + SETTLE:
        return d
    return cal.prev_session(d)


def load(root, settings: Settings, first: date, last: date | None = None, only: list[str] | None = None, *,
         fmp: FmpClient | None = None, now: datetime | None = None, batch: int = BATCH, log=print) -> str:
    """Load the history first..last into the store under root (created if missing). Returns the data version after
    loading.
    last defaults to the last trading day that has closed. only: load only these codes (FMP spelling), for trial runs;
    benchmark ETFs are always loaded."""
    last = last or last_settled_session(now)
    if first > last:
        raise QuantLabError(f"Load range is empty: {first} to {last}")
    store = Store.init(root)
    start = store.version
    own = fmp is None
    fmp = fmp or FmpClient(settings.fmp_api_key, settings.fmp_rate, int(settings.fmp_budget_gb * 1024 ** 3),
                           usage_path=store.root / "raw" / "fmp" / "_usage.json")
    # one recorder for the whole load, set before the first call: the listing and profiles fetched before the first
    # commit are archived too, and nothing fetched between two commits is lost (#369)
    recorder = Recorder()
    fmp.set_recorder(recorder)
    try:
        store = _load_securities(store, fmp, recorder, last, only, log)
        sec, sym = store.read("securities"), store.read("symbols")
        symbols = tracked_symbols(sec, sym)
        if only is not None:
            symbols = {s: sid for s, sid in symbols.items() if s in set(only) | set(BENCHMARKS)}
        progress = _Progress(store.root / "raw" / "_load.json", first, last)
        if progress.resumed:
            first, last = progress.first, progress.last
            log(f"Resuming the last load: same range {first} to {last}, {len(progress.done):,} securities already loaded")
        todo = [s for s in symbols if symbols[s] not in progress.done]
        log(f"Load {first} to {last}: {len(symbols):,} securities, {len(todo):,} not loaded yet")
        # quarters = -(-(last - first).days // 91) + EXTRA_QUARTERS      # quarters in the range, plus 3 more years back
        quarters = -(-(last - first).days // 91) + EXTRA_QUARTERS
        for i, part in enumerate(chunks(todo, batch), 1):
            store, failed = _load_batch(store, fmp, recorder, {s: symbols[s] for s in part}, first, last, quarters, log)
            if len(failed) > max(2, MAX_BATCH_FAILURES * len(part)):
                raise FmpError("load", f"Batch {i}: {len(failed)} of {len(part)} securities could not be fetched, stopping. "
                                       f"What is already loaded is kept; find the cause and rerun to continue")
            # progress.add([symbols[s] for s in part if s not in failed])      # those not fetched are not recorded, and
            # are tried again on a rerun
            progress.add([symbols[s] for s in part if s not in failed])
            log(f"  Batch {i} ({len(part)} securities) done, {fmp.calls:,} calls and {fmp.bytes / 1e6:,.0f} MB so far"
                + (f"; {len(failed)} could not be fetched: {', '.join(sorted(failed)[:8])}" if failed else ""))
        store = _load_calendar(store, first, last)
        store = _load_fx(store, fmp, recorder, first, last, log)
        store = recorder.archive(store, "Load: FMP responses with no data to write", since=start)
    finally:
        if own:
            fmp.close()
    return store.version


def _load_securities(store: Store, fmp: FmpClient, recorder: Recorder, day: date, only: list[str] | None, log) -> Store:
    """Register symbols not in the store yet. recorder: the load's, already set on fmp; flushed into this commit."""
    current = current_symbols(store.read("symbols"))
    if only is not None:
        wanted = list(dict.fromkeys([*BENCHMARKS, *only]))
    else:
        listing = securities.fetch_listing(fmp)
        wanted = list(dict.fromkeys([*BENCHMARKS, *securities.EXTRA, *listing["symbol"]]))
    unknown = [s for s in wanted if s not in current.index]
    if not unknown:
        return store
    txn = store.begin(f"Load: security list ({len(unknown)} new symbols)")
    profiles = securities.fetch_profiles(fmp, unknown)
    existing = store.read("securities", ["sid"])
    next_sid = int(existing["sid"].max()) + 1 if len(existing) else 1
    sec, sym = securities.new_rows(profiles, next_sid, day)
    txn.append("securities", sec)
    txn.append("symbols", sym)
    recorder.flush(txn)
    missing = sorted(set(unknown) - set(profiles["symbol"]))
    log(f"Securities: {len(sec):,} added" + (f"; no profile for {len(missing)} symbols ({', '.join(missing[:8])})" if missing else ""))
    return Store(store.root, txn.commit())


def _load_batch(store: Store, fmp: FmpClient, recorder: Recorder, symbols: dict[str, int], first: date, last: date,
                quarters: int, log) -> tuple[Store, set[str]]:
    """Load a batch of securities and commit. Returns (the new version's Store, codes that could not be fetched).
    recorder: the load's, already set on fmp; flushed into this commit."""
    txn = store.begin(f"Load: {len(symbols)} securities, {first} to {last}")
    ctx = Context(store=store, txn=txn, fmp=fmp, day=last, log=log)
    try:
        px, failed_prices = prices.fetch_prices(fmp, symbols, first, last)
        failed = set(failed_prices)
        ctx.write("prices_daily", px)
        splits, dividends = prices.fetch_actions(fmp, symbols, first, last)
        ctx.write("splits", splits)
        ctx.write("dividends", dividends)
        caps = prices.fetch_cap_history(fmp, symbols, first, last)
        no_seed = pd.DataFrame(columns=["sid", "date", "shares"])
        ctx.write("market_cap", prices.cap_rows(caps, px, splits, no_seed))

        sec = ctx.read("securities")
        etfs = set(sec.loc[sec["security_type"] == "etf", "sid"])
        companies = {s: sid for s, sid in symbols.items() if sid not in etfs}
        if companies:
            fresh, failed_statements = statements.fetch(fmp, companies, "Q", quarters)
            failed |= set(failed_statements)
            # fresh = fresh[fresh["known_date"] <= pd.Timestamp(last)]        # drop those whose known date has not
            # arrived
            fresh = fresh[fresh["known_date"] <= pd.Timestamp(last)]
            existing = ctx.read("statements", where="sid in (select unnest(?::integer[]))",
                                params=[list(companies.values())])
            add = statements.merge_versions(existing, fresh, last)
            # ctx.write("statements", add[add["version"] == 1])        # loading history produces no "restatements":
            # existing report periods are left alone
            ctx.write("statements", add[add["version"] == 1])

        # if len(px):                                           # a security "exists" from its first day with a price
        if len(px):
            first_price = px.groupby("sid")["date"].min()
            sec_fix, sym_fix = securities.set_first_dates(sec, ctx.read("symbols"), first_price)
            ctx.write("securities", sec_fix)
            txn.write("symbols", sym_fix)
        recorder.flush(txn)
        version = txn.commit()
    except BaseException:
        txn.abort()
        raise
    return Store(store.root, version), failed


def _load_calendar(store: Store, first: date, last: date) -> Store:
    """Trading calendar = the days SPY has prices."""
    days = store.sql("select distinct p.date from prices_daily p join symbols y on y.sid = p.sid "
                     "where y.symbol_fmp = 'SPY' and p.date >= ? and p.date <= ? order by 1", [first, last])["date"]
    if days.empty:
        raise QuantLabError("SPY has no prices after the load, so the trading calendar cannot be built")
    txn = store.begin("Load: trading calendar")
    txn.append("calendar", pd.DataFrame({"date": days, "is_half_day": [cal.is_half_day(d.date()) for d in days]}))
    return Store(store.root, txn.commit())


def _load_fx(store: Store, fmp: FmpClient, recorder: Recorder, first: date, last: date, log) -> Store:
    """Currencies seen in the statements (excluding USD), FX rates for first..last. Currencies already there are not
    refetched (when resuming)."""
    used = fx.used_currencies(store.read("statements", ["currency"]))
    todo = [c for c in used if c not in set(store.read("fx_daily", ["currency"])["currency"])]
    if not todo:
        return store
    rows, failed = fx.fetch(fmp, todo, first, last)
    txn = store.begin(f"Load: FX ({len(todo)} foreign currencies)")
    if len(rows):
        txn.append("fx_daily", rows)
    recorder.flush(txn)
    log(f"FX: {len(todo)} foreign currencies, {len(rows):,} rows" + (f"; could not fetch {', '.join(failed)}" if failed else ""))
    return Store(store.root, txn.commit())


class _Progress:
    """How far loading got: {"first": start of the load range, "last": end, "done": [sids finished]}.

    Condition for continuing the last load: the last start is not later than the start wanted now (the range loaded last
    time covers this one).
    So resuming after a few days, when the default start has moved a few days later, still joins up; only when the start
    moves earlier (backfilling earlier history) do we start over.
    When joining up, the last start and end are reused, so every security is loaded over the same stretch. The days
    after that are filled by the daily update."""

    def __init__(self, path, first: date, last: date):
        self.path, self.first, self.last = path, first, last
        self.done: set[int] = set()
        self.resumed = False
        if path.exists():
            saved = json.loads(path.read_text())
            saved_first = date.fromisoformat(saved["first"]) if saved.get("first") else None
            if saved_first is not None and saved_first <= first and saved.get("done"):
                self.first, self.resumed = saved_first, True
                self.last = date.fromisoformat(saved["last"]) if saved.get("last") else last
                self.done = set(saved["done"])

    def add(self, sids: list[int]) -> None:
        self.done |= set(sids)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"first": self.first.isoformat(), "last": self.last.isoformat(),
                                         "done": sorted(self.done)}))
