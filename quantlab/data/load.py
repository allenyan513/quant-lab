"""First load: load a stretch of history into the store in one pass.

It uses the same ingesters as the daily update, only batched by securities and with a range of history:
  1. Securities: take today's list and issue ids to codes not yet there (one profile per code; its sector is the first
  row of sectors)
  2. Batches (200 at a time by default), one transaction and one commit per batch: prices, splits and dividends, market
  cap, quarterly and annual statements, earnings announcements, analyst ratings
  3. Trading calendar: the days SPY has prices
  4. FX rates of the currencies the statements use

It can resume after an interruption: after each batch commits, the securities finished are recorded in <data
dir>/raw/_load.json, and a rerun skips them. History can't be extended backwards later: for more years, load into a new
data directory.

In the loaded history, all statements are version 1 and known_date comes from the receipt time the source gives now:
restatements cannot be seen. This is a known bias.
"""
import json
from datetime import date, datetime

import pandas as pd

from quantlab.core import NY
from quantlab.core.errors import QuantLabError
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data import providers
from quantlab.data.ingest import BENCHMARKS, ETFS, Context, current_symbols, fx, prices, sectors, securities, statements
from quantlab.data.providers.base import Provider, SourceError, chunks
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
         source: Provider | None = None, now: datetime | None = None, batch: int = BATCH, log=print) -> str:
    """Load the history first..last into the store under root (created if missing). Returns the data version after
    loading.
    last defaults to the last trading day that has closed. only: load only these codes (the source's spelling), for
    trial runs; benchmark ETFs are always loaded. source: where the data comes from (default: FMP with settings' key)."""
    last = last or last_settled_session(now)
    if first > last:
        raise QuantLabError(f"Load range is empty: {first} to {last}")
    store = Store.init(root)
    start = store.version
    own = source is None
    source = source or providers.connect(settings)
    # one recorder for the whole load, set before the first call: the listing and profiles fetched before the first
    # commit are archived too, and nothing fetched between two commits is lost (#369)
    recorder = Recorder(source.name)
    source.set_recorder(recorder)
    source.set_progress(log)
    try:
        store = _load_securities(store, source, recorder, first, last, only, log)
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
            store, failed = _load_batch(store, source, recorder, {s: symbols[s] for s in part}, first, last, quarters, log)
            if len(failed) > max(2, MAX_BATCH_FAILURES * len(part)):
                raise SourceError(f"Load batch {i}: {len(failed)} of {len(part)} securities could not be fetched, stopping. "
                                  f"What is already loaded is kept; find the cause and rerun to continue")
            # progress.add([symbols[s] for s in part if s not in failed])      # those not fetched are not recorded, and
            # are tried again on a rerun
            progress.add([symbols[s] for s in part if s not in failed])
            log(f"  Batch {i} ({len(part)} securities) done, {source.calls:,} calls and {source.bytes / 1e6:,.0f} MB so far"
                + (f"; {len(failed)} could not be fetched: {', '.join(sorted(failed)[:8])}" if failed else ""))
        store = _load_calendar(store, first, last)
        store = _load_fx(store, source, recorder, first, last, log)
        store = _load_treasury(store, source, recorder, first, last, log)
        store = recorder.archive(store, "Load: source responses with no data to write", since=start)
    finally:
        if own:
            source.close()
    return store.version


def _load_securities(store: Store, source: Provider, recorder: Recorder, first: date, day: date, only: list[str] | None,
                     log) -> Store:
    """Register symbols not in the store yet, with each company's sector as its first sectors row (dated from the load
    start: the sector seen today is taken as its value all along, ingest/sectors.py). recorder: the load's, already set
    on the source; flushed into this commit."""
    current = current_symbols(store.read("symbols"))
    if only is not None:
        wanted = list(dict.fromkeys([*BENCHMARKS, *only]))
    else:
        listing = source.listing()
        wanted = list(dict.fromkeys([*BENCHMARKS, *ETFS, *listing["symbol"]]))
    unknown = [s for s in wanted if s not in current.index]
    if not unknown:
        return store
    txn = store.begin(f"Load: security list ({len(unknown)} new symbols)")
    profiles = source.profiles(unknown)
    existing = store.read("securities", ["sid"])
    next_sid = int(existing["sid"].max()) + 1 if len(existing) else 1
    sec, sym = securities.new_rows(profiles, next_sid, day)
    txn.append("securities", sec)
    txn.append("symbols", sym)
    companies = profiles.assign(sid=profiles["symbol"].map(dict(zip(sym["symbol_fmp"], sym["sid"], strict=True))))
    companies = companies[companies["sid"].isin(set(sec.loc[sec["security_type"] != "etf", "sid"]))]
    rows = sectors.sector_rows(companies, pd.DataFrame(columns=sectors.COLUMNS),
                               pd.Series(pd.Timestamp(first), index=companies["sid"]), day)
    if len(rows):
        txn.append("sectors", rows)
    recorder.flush(txn)
    missing = sorted(set(unknown) - set(profiles["symbol"]))
    log(f"Securities: {len(sec):,} added" + (f"; no profile for {len(missing)} symbols ({', '.join(missing[:8])})" if missing else ""))
    return Store(store.root, txn.commit())


def _load_batch(store: Store, source: Provider, recorder: Recorder, symbols: dict[str, int], first: date, last: date,
                quarters: int, log) -> tuple[Store, set[str]]:
    """Load a batch of securities and commit. Returns (the new version's Store, codes that could not be fetched).
    recorder: the load's, already set on the source; flushed into this commit."""
    txn = store.begin(f"Load: {len(symbols)} securities, {first} to {last}")
    ctx = Context(store=store, txn=txn, source=source, day=last, log=log)
    try:
        px, failed_prices = source.prices(symbols, first, last)
        failed = set(failed_prices)
        ctx.write("prices_daily", px)
        splits, dividends = source.actions(symbols, first, last)
        ctx.write("splits", splits)
        ctx.write("dividends", dividends)
        caps = source.market_caps(symbols, first, last)            # empty from a source without them: see below

        sec = ctx.read("securities")
        etfs = set(sec.loc[sec["security_type"] == "etf", "sid"])
        companies = {s: sid for s, sid in symbols.items() if sid not in etfs}
        if companies:
            quarterly, failed_statements = source.statements(companies, "Q", quarters)
            annual, _ = source.statements(companies, "A", quarters // 4 + 1)
            failed |= set(failed_statements)
            fresh = _known_by(pd.concat([quarterly, annual], ignore_index=True), last)
            existing = ctx.read("statements", where="sid in (select unnest(?::integer[]))",
                                params=[list(companies.values())])
            add = statements.merge_versions(existing, fresh, last)
            # loading history produces no "restatements": existing report periods are left alone
            ctx.write("statements", add[add["version"] == 1])
            for dataset, table in (("earnings", "earnings"), ("ratings", "ratings")):
                if dataset in source.datasets:                 # the whole history the source has, up to the load's end
                    rows, _ = getattr(source, dataset)(companies)
                    ctx.write(table, _known_by(rows, last))
        if "market_caps" in source.datasets:
            seed = pd.DataFrame(columns=["sid", "date", "shares"])
        else:                                     # the source has none: the statements' shares x the close
            seed = prices.statement_shares(ctx.read("statements", where="sid in (select unnest(?::integer[]))",
                                                    params=[list(symbols.values())]), splits)
        ctx.write("market_cap", prices.cap_rows(caps, px, splits, seed))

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


def _known_by(rows: pd.DataFrame, last: date) -> pd.DataFrame:
    """Drop rows whose known date has not arrived by the load's end: the daily update brings them."""
    return rows[pd.to_datetime(rows["known_date"]) <= pd.Timestamp(last)] if len(rows) else rows


def _load_calendar(store: Store, first: date, last: date) -> Store:
    """Trading calendar = the days SPY has prices."""
    days = store.sql("select distinct p.date from prices_daily p join symbols y on y.sid = p.sid "
                     "where y.symbol_fmp = 'SPY' and p.date >= ? and p.date <= ? order by 1", [first, last])["date"]
    if days.empty:
        raise QuantLabError("SPY has no prices after the load, so the trading calendar cannot be built")
    txn = store.begin("Load: trading calendar")
    txn.append("calendar", pd.DataFrame({"date": days, "is_half_day": [cal.is_half_day(d.date()) for d in days]}))
    return Store(store.root, txn.commit())


def _load_fx(store: Store, source: Provider, recorder: Recorder, first: date, last: date, log) -> Store:
    """Currencies seen in the statements (excluding USD), FX rates for first..last. Currencies already there are not
    refetched (when resuming)."""
    used = fx.used_currencies(store.read("statements", ["currency"]))
    todo = [c for c in used if c not in set(store.read("fx_daily", ["currency"])["currency"])]
    if not todo:
        return store
    if "fx" not in source.datasets:
        log(f"FX: {source.title} doesn't provide FX rates; statements in {', '.join(todo)} stay unconverted")
        return store
    rows, failed = source.fx(todo, first, last)
    txn = store.begin(f"Load: FX ({len(todo)} foreign currencies)")
    if len(rows):
        txn.append("fx_daily", rows)
    recorder.flush(txn)
    log(f"FX: {len(todo)} foreign currencies, {len(rows):,} rows" + (f"; could not fetch {', '.join(failed)}" if failed else ""))
    return Store(store.root, txn.commit())


def _load_treasury(store: Store, source: Provider, recorder: Recorder, first: date, last: date, log) -> Store:
    """Treasury yields for first..last; skipped when the table already has rows (when resuming)."""
    if "treasury" not in source.datasets or len(store.read("treasury_daily", ["date"])):
        return store
    rows, failed = source.treasury(first, last)
    txn = store.begin("Load: Treasury yields")
    if len(rows):
        txn.append("treasury_daily", rows)
    recorder.flush(txn)
    log(f"Treasury yields: {len(rows):,} rows" + (f"; could not fetch {', '.join(failed)}" if failed else ""))
    return Store(store.root, txn.commit())


class _Progress:
    """How far loading got: {"first": start of the load range, "last": end, "done": [sids finished]}.

    Condition for continuing the last load: the last start is not later than the start wanted now (the range loaded last
    time covers this one).
    So resuming after a few days, when the default start has moved a few days later, still joins up; only when the start
    moves earlier do we start over.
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
