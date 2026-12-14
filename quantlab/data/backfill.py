"""History backfill, and adding companies that have since been delisted.

Backfill: fill the history before the first load (the last 3 years) back to 2006 (or the earliest year the source has).
- Uses the same ingesters as the daily update and the first load, only with a different date range.
- Writes only things **earlier** than the existing data: prices, market cap, splits and dividends are written only for
  days before the "load start" (the first day of calendar);
  statements, announcements and ratings add only what is missing (report periods, announcement dates, rating dates) and
  never touch an existing row. So it never touches what the daily update wrote.
- Batched by securities (200 by default), one transaction and one commit per batch. Progress is recorded in <data
  dir>/raw/_backfill.json: which securities are done for each table.
  If interrupted, rerun and it continues with what is not done.
- One run may have a traffic limit (--budget-gb, budget_gb; default none); it stops when reached and the next run continues.
"""
import json
import re
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from quantlab.core.errors import QuantLabError
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data import providers
from quantlab.data.ingest import Context, delistings, fx, prices, sectors, securities, statements
from quantlab.data.providers.base import Provider, chunks
from quantlab.data.schemas import TABLES as SPECS
from quantlab.data.store import Store
from quantlab.data.update import Recorder, tracked_symbols

TABLES = ("prices", "actions", "caps", "statements", "annual", "earnings", "ratings", "sectors", "fx")
NEEDS = {"earnings": "earnings", "ratings": "ratings", "fx": "fx"}     # tables only some sources provide (base.OPTIONAL)
QUARTERS = 100                   # how many quarterly statement periods per request: 25 years
YEARS = 25


@dataclass
class BackfillReport:
    version: str
    # how many securities were finished for each table this time
    done: dict[str, int] = field(default_factory=dict)
    rows: dict[str, int] = field(default_factory=dict)        # how many rows were written to each table this time
    left: dict[str, int] = field(default_factory=dict)        # how many securities are left undone for each table
    # why it stopped (traffic limit reached); empty if finished
    stopped: str = ""
    failed: list[str] = field(default_factory=list)


def backfill(root, settings: Settings, first: date, tables: tuple[str, ...] = TABLES, *, source: Provider | None = None,
             batch: int = 200, budget_gb: float | None = None, only: list[str] | None = None, log=print) -> BackfillReport:
    """Fill the history since first and before the load start into the store. Returns a report; if not finished (traffic
    limit reached), stopped says why, and a rerun continues.
    tables: which ones to fill (a subset of TABLES). only: fill only these codes (for trial runs)."""
    bad = set(tables) - set(TABLES)
    if bad:
        raise QuantLabError(f"Unknown tables: {sorted(bad)}; choose from {', '.join(TABLES)}")
    store = Store(root)
    start = store.info("calendar")["min_date"]
    if start is None:
        raise QuantLabError("The data store is empty. Do the first load first (quantlab.data.load.load)")
    progress = _BackfillProgress(store.root / "raw" / "_backfill.json", first, date.fromisoformat(start))
    # load start: only what is earlier belongs to backfill. Fixed at the first backfill
    cutoff = progress.cutoff
    if first >= cutoff:
        raise QuantLabError(f"Backfill start {first} is not before the first day of existing data {cutoff}, nothing to fill")
    symbols = tracked_symbols(store.read("securities"), store.read("symbols"))
    if only is not None:
        symbols = {s: sid for s, sid in symbols.items() if s in set(only) or s == "SPY"}
    own = source is None
    source = source or providers.connect(settings)
    lacking = [t for t in tables if t in NEEDS and NEEDS[t] not in source.datasets]
    if lacking:
        log(f"Backfill: {source.title} doesn't provide {', '.join(lacking)}, skipped")
        tables = tuple(t for t in tables if t not in lacking)
    if "caps" in tables and "market_caps" not in source.datasets:      # derived from the statements' shares: after them
        tables = (*(t for t in tables if t != "caps"), "caps")
    budget = None if budget_gb is None else budget_gb * 1e9
    report = BackfillReport(store.version)
    try:
        # SPY first: the trading calendar depends on it
        order = sorted(symbols, key=lambda s: (s != "SPY", symbols[s]))
        for table in tables:
            if table == "fx":                                # FX goes by currency, not by security
                store = _backfill_fx(store, source, first, progress, report, log)
                continue
            todo = [s for s in order if symbols[s] not in progress.done(table)]
            log(f"Backfill {table}: {first} to {cutoff - timedelta(days=1)}, {len(todo):,} securities to do")
            for part in chunks(todo, batch):
                if budget is not None and source.bytes >= budget:
                    report.stopped = f"This run has used {source.bytes / 1e9:.2f} GB of traffic, reaching the {budget_gb} GB limit"
                    break
                store, rows, failed = _batch(store, source, table, {s: symbols[s] for s in part}, first, cutoff, log)
                progress.add(table, [symbols[s] for s in part if s not in failed])
                report.done[table] = report.done.get(table, 0) + len(part) - len(failed)
                report.rows[table] = report.rows.get(table, 0) + rows
                report.failed += failed
                log(f"  {table}: {len(part)} securities, wrote {rows:,} rows, {source.calls:,} calls and {source.bytes / 1e6:,.0f} MB so far"
                    + (f"; {len(failed)} could not be fetched" if failed else ""))
            if report.stopped:
                break
        if "prices" in tables:
            store = _extend_calendar(store, first, cutoff)
    finally:
        if own:
            source.close()
    report.version = store.version
    report.left = {t: len([s for s in symbols if symbols[s] not in progress.done(t)]) for t in tables if t != "fx"}
    if "fx" in tables:
        report.left["fx"] = len(set(fx.used_currencies(store.read("statements", ["currency"]))) - progress.done("fx"))
    return report


def _batch(store: Store, source: Provider, table: str, symbols: dict[str, int], first: date, cutoff: date,
           log) -> tuple[Store, int, list[str]]:
    """Fill one thing for a batch of securities and commit. Returns (the new version's Store, rows written, codes that
    could not be fetched)."""
    txn = store.begin(f"Backfill {table}: {len(symbols)} securities from {first}")
    recorder = Recorder(source.name)
    source.set_recorder(recorder)
    ctx = Context(store=store, txn=txn, source=source, day=cutoff, log=log)
    last = cutoff - timedelta(days=1)
    sec = ctx.read("securities")
    etfs = set(sec.loc[sec["security_type"] == "etf", "sid"])
    companies = {s: sid for s, sid in symbols.items() if sid not in etfs}
    failed: list[str] = []
    try:
        if table == "prices":
            px, failed = source.prices(symbols, first, last)
            ctx.write("prices_daily", _before(px, "date", cutoff))
            if len(px):
                first_price = px.groupby("sid")["date"].min()
                sec_fix, sym_fix = securities.set_first_dates(sec, ctx.read("symbols"), first_price)
                ctx.write("securities", sec_fix)
                txn.write("symbols", sym_fix)
                _move_first_sector(ctx, sec, sec_fix)
        elif table == "actions":
            splits, dividends = source.actions(symbols, first, last)
            ctx.write("splits", _new_keys(ctx, "splits", _before(splits, "date", cutoff)))
            ctx.write("dividends", _new_keys(ctx, "dividends", _before(dividends, "ex_date", cutoff)))
        elif table == "caps":
            caps = source.market_caps(symbols, first, last)
            px = ctx.read("prices_daily", ["sid", "date", "close"], "date < ? and sid in (select unnest(?::integer[]))",
                          [cutoff, list(symbols.values())])
            splits = ctx.read("splits", ["sid", "date", "ratio"])
            if "market_caps" in source.datasets:
                seed = pd.DataFrame(columns=["sid", "date", "shares"])
            else:                                # the source has none: the statements' shares x the close
                seed = prices.statement_shares(ctx.read("statements", where="sid in (select unnest(?::integer[]))",
                                                        params=[list(symbols.values())]))
            ctx.write("market_cap", _before(prices.cap_rows(caps, px, splits, seed), "date", cutoff))
        elif table in ("statements", "annual"):
            freq, limit = ("Q", QUARTERS) if table == "statements" else ("A", YEARS)
            fresh, failed = source.statements(companies, freq, limit)
            ctx.write("statements", _new_periods(ctx, fresh, cutoff))
        elif table == "earnings":
            rows, failed = source.earnings(companies)
            ctx.write("earnings", _new_keys(ctx, "earnings", _known_by(ctx, rows)))
        elif table == "ratings":
            rows, failed = source.ratings(companies)
            ctx.write("ratings", _new_keys(ctx, "ratings", _known_by(ctx, rows)))
        elif table == "sectors":
            p = source.profiles(list(companies))
            _write_sectors(ctx, p.assign(sid=p["symbol"].map(companies)), sec, cutoff)
            failed = sorted(set(companies) - set(p["symbol"]))
        recorder.flush(txn)
        version = txn.commit()
    except BaseException:
        txn.abort()
        raise
    return Store(store.root, version), sum(ctx.rows.values()), failed


def _backfill_fx(store: Store, source: Provider, first: date, progress: "_BackfillProgress", report: BackfillReport,
                 log) -> Store:
    """Currencies used in statements; FX rates from first to the last day of existing data. The FX table is new, so it
    is not limited to before the load start; only rows not yet present are added."""
    used = fx.used_currencies(store.read("statements", ["currency"]))
    todo = [c for c in used if c not in progress.done("fx")]
    log(f"Backfill fx: {len(used)} foreign currencies, {len(todo)} to do")
    if not todo:
        return store
    last = date.fromisoformat(store.info("calendar")["max_date"])
    recorder = Recorder(source.name)        # its own: the last _batch's recorder was already flushed (#369)
    source.set_recorder(recorder)
    rows, failed = source.fx(todo, first, last)
    if len(rows):
        have = store.read("fx_daily", ["currency", "date"])
        if len(have):
            hit = pd.MultiIndex.from_frame(rows[["currency", "date"]]).isin(pd.MultiIndex.from_frame(have))
            rows = rows[~hit]
    txn = store.begin(f"Backfill fx: {len(todo)} foreign currencies from {first}")
    if len(rows):
        txn.append("fx_daily", rows)
    recorder.flush(txn)
    store = Store(store.root, txn.commit())
    progress.add("fx", [c for c in todo if c not in failed])
    report.done["fx"], report.rows["fx"] = len(todo) - len(failed), len(rows)
    report.failed += [f"FX {c}" for c in failed]
    log(f"  fx: wrote {len(rows):,} rows, {source.calls:,} calls so far" + (f"; could not fetch {', '.join(failed)}" if failed else ""))
    return store


def _before(df: pd.DataFrame, col: str, cutoff: date) -> pd.DataFrame:
    return df[pd.to_datetime(df[col]) < pd.Timestamp(cutoff)] if len(df) else df


def _known_by(ctx: Context, df: pd.DataFrame) -> pd.DataFrame:
    """Keep only rows knowable before the last day of existing data: later ones belong to the daily update."""
    last = ctx.store.info("calendar")["max_date"]
    return df[pd.to_datetime(df["known_date"]) <= pd.Timestamp(last)] if len(df) and last else df


def _move_first_sector(ctx: Context, old: pd.DataFrame, moved: pd.DataFrame) -> None:
    """A security's first_date moved earlier: its first sector row (recorded under the old first_date) moves with it.
    The sectors table is small, so it is replaced whole."""
    if moved.empty:
        return
    table = ctx.read("sectors")
    was = pd.to_datetime(old.set_index("sid")["first_date"])
    now = pd.to_datetime(moved.set_index("sid")["first_date"])
    first = table.sort_values("date").drop_duplicates("sid")
    first = first[first["sid"].isin(now.index) & (first["date"] == first["sid"].map(was))]
    if first.empty:
        return
    keep = table.drop(index=first.index)
    ctx.txn.write("sectors", pd.concat([keep, first.assign(date=first["sid"].map(now), known_date=first["sid"].map(now))],
                                       ignore_index=True))


def _new_keys(ctx: Context, table: str, df: pd.DataFrame) -> pd.DataFrame:
    """Keep only primary keys not yet in the table: backfill does not change existing rows."""
    if df.empty:
        return df
    key = list(SPECS[table].key)
    have = ctx.read(table, key, "sid in (select unnest(?::integer[]))", [sorted(set(df["sid"].astype(int)))])
    if have.empty:
        return df
    df = df.copy()
    for k in key:
        if k != "sid" and SPECS[table].columns[k] == "date32":
            df[k] = pd.to_datetime(df[k])
    hit = pd.MultiIndex.from_frame(df[key]).isin(pd.MultiIndex.from_frame(have[key].astype({"sid": df["sid"].dtype})))
    return df[~hit]


def _new_periods(ctx: Context, fresh: pd.DataFrame, cutoff: date) -> pd.DataFrame:
    """Statements add only report periods not yet present (version 1), and whose known date is before the load start or
    within the existing data range: existing report periods are left alone."""
    if fresh.empty:
        return fresh
    existing = ctx.read("statements", where="sid in (select unnest(?::integer[]))",
                        params=[sorted(set(fresh["sid"].astype(int)))])
    add = statements.merge_versions(existing, fresh, cutoff)
    add = add[add["version"] == 1]
    last = ctx.store.info("calendar")["max_date"]
    return add[add["known_date"] <= pd.Timestamp(last)] if last else add


def _write_sectors(ctx: Context, profiles: pd.DataFrame, sec: pd.DataFrame, day: date) -> None:
    if profiles.empty:
        return
    existing = ctx.read("sectors", where="sid in (select unnest(?::integer[]))", params=[sorted(set(profiles["sid"]))])
    first = pd.to_datetime(sec.set_index("sid")["first_date"])
    rows = sectors.sector_rows(profiles, existing, first, day)
    # backfill only adds the row seen for the first time
    ctx.write("sectors", rows[~rows["sid"].isin(set(existing["sid"]))])


def _extend_calendar(store: Store, first: date, cutoff: date) -> Store:
    """Extend the trading calendar backwards: the days SPY has prices between first..cutoff."""
    days = store.sql("select distinct p.date from prices_daily p join symbols y on y.sid = p.sid "
                     "where y.symbol_fmp = 'SPY' and p.date >= ? and p.date < ? order by 1", [first, cutoff])["date"]
    if days.empty:
        return store
    txn = store.begin(f"Backfill: trading calendar {days.iloc[0].date()} to {days.iloc[-1].date()}")
    txn.append("calendar", pd.DataFrame({"date": days, "is_half_day": [cal.is_half_day(d.date()) for d in days]}))
    return Store(store.root, txn.commit())


class _BackfillProgress:
    """How far backfill has got: {"first": start, "cutoff": the load start, "done": {table: [sid]}}.
    cutoff is fixed at the first backfill (backfill extends the calendar backwards, so the first day of the calendar
    cannot be looked at afresh each time). If the start moved earlier, start over."""

    def __init__(self, path: Path, first: date, cutoff: date):
        self.path, self.first, self.cutoff = path, first, cutoff
        self._done: dict[str, set[int]] = {}
        if path.exists():
            saved = json.loads(path.read_text())
            self.cutoff = date.fromisoformat(saved.get("cutoff") or cutoff.isoformat())
            if saved.get("first") and date.fromisoformat(saved["first"]) <= first:
                self.first = date.fromisoformat(saved["first"])
                self._done = {t: set(v) for t, v in saved.get("done", {}).items()}

    def done(self, table: str) -> set[int]:
        return self._done.get(table, set())

    def add(self, table: str, sids: list[int]) -> None:
        self._done.setdefault(table, set()).update(sids)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"first": self.first.isoformat(), "cutoff": self.cutoff.isoformat(),
                                         "done": {t: sorted(v) for t, v in self._done.items()}}))


# -- Adding companies that have been delisted --

US = ("NASDAQ", "NYSE", "AMEX")
_FUND_NAME = re.compile(r"\bETF\b|\bETN\b|\bFund\b|\bFunds\b|iShares|ProShares|Direxion|SPDR|Invesco .*Shares", re.I)
# there must be prices in this many days before the delisting date to count as the same company (codes get reused)
MATCH_DAYS = 30
# price overlap of more than this many days with another common stock of the same company: it was not actually delisted
OVERLAP_DAYS = 30


@dataclass
class DelistedReport:
    version: str
    # on the three US exchanges in the delisted list (after deduplication)
    listed: int = 0
    skipped: dict[str, int] = field(default_factory=dict)    # not taken, by reason
    added: int = 0                                            # registered and data fetched
    rows: dict[str, int] = field(default_factory=dict)
    left: int = 0
    stopped: str = ""
    examples: list[str] = field(default_factory=list)


def candidates(delisted: list[dict], current: set[str], today: date) -> tuple[list[dict], dict[str, int]]:
    """Delisted list -> candidates to add. Pure function. The three US exchanges; delisting date not after today; keep
    only the most recent delisting for a code;
    drop codes now used by a security on the list (the source gives data by code, and what comes back would be the current
    company). Returns (candidates, counts of those not taken by reason)."""
    skipped: dict[str, int] = {}
    latest: dict[str, dict] = {}
    for x in delisted:
        sym, when = x.get("symbol"), str(x.get("delisted_date") or "")[:10]
        if not sym or x.get("exchange") not in US:
            continue
        try:
            d = date.fromisoformat(when)
        except ValueError:
            skipped["no delisting date"] = skipped.get("no delisting date", 0) + 1
            continue
        if d > today:
            skipped["delisting date in the future"] = skipped.get("delisting date in the future", 0) + 1
            continue
        if sym not in latest or d > latest[sym]["_date"]:
            latest[sym] = {**x, "_date": d}
    out = []
    for sym, x in sorted(latest.items()):
        if sym in current:
            skipped["symbol now used by another security"] = skipped.get("symbol now used by another security", 0) + 1
            continue
        out.append(x)
    return out, skipped


def match_prices(px: pd.DataFrame, delisted_on: dict[int, date]) -> tuple[pd.DataFrame, set[int]]:
    """Match identity: only those with prices in the MATCH_DAYS days before the delisting date count as the same
    company; prices after the delisting date are cut off. Pure function.
    Returns (prices kept, matched sids)."""
    if px.empty:
        return px, set()
    end = px["sid"].map(lambda s: pd.Timestamp(delisted_on[int(s)]))
    px = px[px["date"] <= end]
    last = px.groupby("sid")["date"].max()
    ok = {int(s) for s, d in last.items() if d >= pd.Timestamp(delisted_on[int(s)]) - pd.Timedelta(days=MATCH_DAYS)}
    return px[px["sid"].isin(ok)].reset_index(drop=True), ok


def not_really_gone(cand: pd.DataFrame, others: pd.DataFrame) -> set[int]:
    """Candidates that were not actually delisted. Pure function. Columns of cand, others: sid, company_id, first, last
    (first and last day of prices).

    FMP's delisted list is mixed with code changes (MMC became MRSH), merged other share classes (UHALB), and notes of
    the same company,
    and under the old code the whole history can still be fetched, so adding it would count the same company twice. How
    we tell: the same company_id (CIK) has another common stock,
    and the price dates overlap it by more than OVERLAP_DAYS days. others (already in the store) always win; among cand
    that overlap each other keep only the one delisted latest
    (if equally late, the smaller sid). Those without a CIK (company_id starting with S) are not compared. Those that
    follow one after another without overlapping (FMP split the history when the code changed)
    are not duplicates and are kept."""
    a = cand[~cand["company_id"].str.startswith("S")]
    if a.empty:
        return set()
    b = pd.concat([others.assign(_old=True), cand.assign(_old=False)], ignore_index=True)
    pairs = a.merge(b[~b["company_id"].str.startswith("S")], on="company_id", suffixes=("", "_o"))
    pairs = pairs[pairs["sid"] != pairs["sid_o"]]
    overlap = (pairs[["last", "last_o"]].min(axis=1) - pairs[["first", "first_o"]].max(axis=1)).dt.days
    pairs = pairs[overlap > OVERLAP_DAYS]
    wins = pairs["_old"] | (pairs["last_o"] > pairs["last"]) | ((pairs["last_o"] == pairs["last"]) & (pairs["sid_o"] < pairs["sid"]))
    return {int(x) for x in pairs.loc[wins, "sid"]}


def add_delisted(root, settings: Settings, first: date = date(2006, 1, 1), *, source: Provider | None = None,
                 batch: int = 200, budget_gb: float | None = None, only: list[str] | None = None, today: date | None = None,
                 log=print) -> DelistedReport:
    """Add to the store the companies on the source's delisted list on the three US exchanges: register them as securities
    (last_date is the last day with a price),
    fetch prices from first up to the delisting, splits and dividends, market cap, quarterly and annual statements,
    announcements, ratings, sectors, and write delistings.
    Only common stock (excluding ADRs) is taken; ETFs, funds, preferred and warrants are not. Progress is recorded in
    raw/_delisted.json, so it can resume."""
    store = Store(root)
    last_day = store.info("calendar")["max_date"]
    if last_day is None:
        raise QuantLabError("The data store is empty. Do the first load first (quantlab.data.load.load)")
    today = today or date.fromisoformat(last_day)
    own = source is None
    source = source or providers.connect(settings)
    progress_path = store.root / "raw" / "_delisted.json"
    done = set(json.loads(progress_path.read_text()).get("done", [])) if progress_path.exists() else set()
    report, start = DelistedReport(store.version), store.version
    # one recorder for the whole run, set before the first call: what is fetched between two commits (the delisted
    # list, the profiles and prices that decide a batch) is archived with the next commit (#369)
    recorder = Recorder(source.name)
    source.set_recorder(recorder)
    try:
        if "delisted" not in source.datasets:
            log(f"{source.title} doesn't provide delisted companies, skipped: backtests see only the companies listed today")
        listing = source.delisted().to_dict("records")
        current = set(store.read("symbols", ["symbol_fmp"], "end_date is null")["symbol_fmp"])
        cand, report.skipped = candidates(listing, current, today)
        if only is not None:
            cand = [x for x in cand if x["symbol"] in set(only)]
        report.listed = len(cand) + report.skipped.get("symbol now used by another security", 0)
        todo = [x for x in cand if x["symbol"] not in done]
        log(f"Delisted list: {len(listing):,} entries, {len(cand):,} candidates on the three US exchanges, {len(todo):,} not done yet")
        for part in chunks(todo, batch):
            if budget_gb is not None and source.bytes >= budget_gb * 1e9:
                report.stopped = f"This run has used {source.bytes / 1e9:.2f} GB of traffic, reaching the {budget_gb} GB limit"
                break
            store, failed = _delisted_batch(store, source, recorder, part, first, report, log)
            done |= {x["symbol"] for x in part} - set(failed)
            progress_path.parent.mkdir(parents=True, exist_ok=True)
            progress_path.write_text(json.dumps({"done": sorted(done)}))
            log(f"  {len(part)} securities: {report.added:,} added so far, {source.calls:,} calls, {source.bytes / 1e6:,.0f} MB"
                + (f"; {len(failed)} could not be fetched" if failed else ""))
        report.left = len([x for x in cand if x["symbol"] not in done])
        store = recorder.archive(store, "Add delisted companies: source responses with no data to write", since=start)
    finally:
        if own:
            source.close()
    report.version = store.version
    return report


def _delisted_batch(store: Store, source: Provider, recorder: Recorder, part: list[dict], first: date,
                    report: DelistedReport, log) -> tuple[Store, list[str]]:
    """Add a batch of delisted companies and commit. Returns (the new version's Store, codes whose prices could not be
    fetched: try again next time). recorder: the run's, already set on source; flushed into this batch's commit."""
    skip = lambda why, n=1: report.skipped.__setitem__(why, report.skipped.get(why, 0) + n)     # noqa: E731
    by_symbol = {x["symbol"]: x for x in part}
    prof = source.profiles(list(by_symbol)).set_index("symbol")
    rows = []
    for sym, x in by_symbol.items():
        p = prof.loc[sym] if sym in prof.index else None
        name = (p["name"] if p is not None else None) or x.get("name")
        is_etf = bool(p["is_etf"]) if p is not None else False
        is_fund = bool(p["is_fund"]) if p is not None else False
        if is_etf or is_fund or _FUND_NAME.search(name or ""):
            skip("ETF or fund")
            continue
        kind, adr, _ = securities.classify(sym, name, False, False, bool(p["is_adr"]) if p is not None else False)
        if kind != "common" or adr:
            skip("ADR, preferred, warrant or unit")
            continue
        rows.append({"symbol": sym, "name": name, "exchange": (p["exchange"] if p is not None else None) or x.get("exchange"),
                     "cik": p["cik"] if p is not None else None, "is_adr": False, "is_etf": False, "is_fund": False,
                     "ipo_date": None, "sector": p["sector"] if p is not None else None,
                     "industry": p["industry"] if p is not None else None, "_delisted": x["_date"]})
    if not rows:
        return store, []
    cand = pd.DataFrame(rows)
    existing = store.read("securities", ["sid"])
    next_sid = int(existing["sid"].max()) + 1 if len(existing) else 1
    # give temporary ids first to fetch prices
    temp = {s: next_sid + i for i, s in enumerate(cand["symbol"])}
    delisted_on = {temp[s]: d for s, d in zip(cand["symbol"], cand["_delisted"], strict=True)}
    last = max(delisted_on.values())
    px, failed = source.prices(temp, first, last)
    px, matched = match_prices(px, delisted_on)
    no_price = [s for s in cand["symbol"] if temp[s] not in matched and s not in failed]
    skip("identity not confirmed (no price in the 30 days before delisting, or the source has no prices)", len(no_price))
    cand = cand[cand["symbol"].map(temp).isin(matched)]
    if cand.empty:
        return store, failed
    # not actually delisted (changed code, other share class, notes): compare price dates with common stock of the same
    # company in the store
    ends = px.groupby("sid")["date"].agg(first="min", last="max")
    mine = pd.DataFrame({"sid": cand["symbol"].map(temp).to_numpy(),
                         "company_id": [securities.company_id(c, temp[s]) for c, s in zip(cand["cik"], cand["symbol"], strict=True)]})
    mine = mine.join(ends, on="sid")
    have = store.read("securities", ["sid", "company_id", "security_type"])
    have = have[(have["security_type"] == "common") & have["company_id"].isin(set(mine["company_id"]))]
    if len(have):
        theirs = store.read("prices_daily", ["sid", "date"], f"sid in ({','.join(str(int(x)) for x in have['sid'])})")
        theirs = have[["sid", "company_id"]].join(theirs.groupby("sid")["date"].agg(first="min", last="max"), on="sid").dropna()
    else:
        theirs = pd.DataFrame(columns=["sid", "company_id", "first", "last"])
    dup = not_really_gone(mine, theirs)
    if dup:
        skip("not really delisted (the same company has another common stock trading: renamed symbol, another share class, notes)", len(dup))
        cand = cand[~cand["symbol"].map(temp).isin(dup)]
        px = px[~px["sid"].isin(dup)]
        if cand.empty:
            return store, failed
    # issue the real ids: sorted by code, consecutive
    sec, sym = securities.new_rows(cand.drop(columns=["_delisted"]), next_sid, date.fromisoformat(store.info("calendar")["max_date"]))
    sid_of = dict(zip(sym["symbol_fmp"], sym["sid"], strict=True))
    remap = {temp[s]: sid_of[s] for s in cand["symbol"]}
    px = px.assign(sid=px["sid"].map(remap))
    span = px.groupby("sid")["date"].agg(["min", "max"])
    sec = sec.assign(first_date=sec["sid"].map(span["min"]), known_date=sec["sid"].map(span["min"]),
                     last_date=sec["sid"].map(span["max"]))
    sym = sym.assign(start_date=sym["sid"].map(span["min"]), known_date=sym["sid"].map(span["min"]),
                     end_date=sym["sid"].map(span["max"]))
    symbols = dict(sid_of)
    txn = store.begin(f"Add delisted companies: {len(symbols)}")
    ctx = Context(store=store, txn=txn, source=source, day=date.fromisoformat(store.info("calendar")["max_date"]), log=log)
    try:
        ctx.write("securities", sec)
        ctx.write("symbols", sym)
        ctx.write("prices_daily", px)
        splits, dividends = source.actions(symbols, first, last)
        until = lambda df, col: df[df[col] <= df["sid"].map(span["max"])] if len(df) else df     # noqa: E731
        splits, dividends = until(splits, "date"), until(dividends, "ex_date")
        ctx.write("splits", splits)
        ctx.write("dividends", dividends)
        caps = source.market_caps(symbols, first, last)
        for freq, limit in (("Q", QUARTERS), ("A", YEARS)):
            fresh, _ = source.statements(symbols, freq, limit)
            ctx.write("statements", _known_by(ctx, fresh))
        seed = pd.DataFrame(columns=["sid", "date", "shares"]) if "market_caps" in source.datasets else \
            prices.statement_shares(ctx.read("statements", where="sid in (select unnest(?::integer[]))",
                                             params=[list(symbols.values())]))       # no caps: statement shares x close
        ctx.write("market_cap", prices.cap_rows(caps, px, splits, seed))
        e, _ = source.earnings(symbols)
        ctx.write("earnings", _known_by(ctx, e))
        r, _ = source.ratings(symbols)
        ctx.write("ratings", _known_by(ctx, r))
        p = cand.assign(sid=cand["symbol"].map(sid_of))[["sid", "sector", "industry"]]
        ctx.write("sectors", sectors.sector_rows(p, ctx.read("sectors").iloc[:0], sec.set_index("sid")["first_date"], ctx.day))
        closes = px[px["date"] >= px["sid"].map(span["max"]) - pd.Timedelta(days=270)]
        ctx.write("delistings", delistings.delisting_rows(sorted(symbols.values()), closes))
        recorder.flush(txn)
        version = txn.commit()
    except BaseException:
        txn.abort()
        raise
    report.added += len(symbols)
    for t, n in ctx.rows.items():
        report.rows[t] = report.rows.get(t, 0) + n
    if len(report.examples) < 12:
        report.examples += [f"{s} ({span.at[sid_of[s], 'max'].date()})" for s in list(symbols)[:3]]
    return Store(store.root, version), failed
