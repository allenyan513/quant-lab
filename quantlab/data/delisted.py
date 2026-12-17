"""Adding companies that have since been delisted, so backtests don't see only the survivors.

Run once after the first load (quantlab/jobs/setup.py): the source's list of delisted companies, those on the three US
exchanges that left on or after the load start, common stock only. Each is registered as a security (its last_date is
its last day with a price) and gets the same tables as a listed company, up to its delisting, plus a delistings row.
Batched (200 by default), one commit per batch; progress is in <data dir>/raw/_delisted.json, so a rerun continues.
"""
import json
import re
from dataclasses import dataclass, field
from datetime import date

import pandas as pd

from quantlab.core.errors import QuantLabError
from quantlab.core.settings import Settings
from quantlab.data import providers
from quantlab.data.ingest import Context, delistings, prices, sectors, securities
from quantlab.data.load import EXTRA_QUARTERS
from quantlab.data.providers.base import Provider, chunks
from quantlab.data.store import Store
from quantlab.data.update import Recorder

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


def candidates(delisted: list[dict], current: set[str], today: date, since: date | None = None
               ) -> tuple[list[dict], dict[str, int]]:
    """Delisted list -> candidates to add. Pure function. The three US exchanges; delisting date not after today, and
    not before since (the load start; None: any); keep only the most recent delisting for a code;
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
        if since is not None and d < since:
            continue                                   # left before the data starts: nothing of it to load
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


def add_delisted(root, settings: Settings, first: date, *, source: Provider | None = None,
                 batch: int = 200, budget_gb: float | None = None, only: list[str] | None = None, today: date | None = None,
                 log=print) -> DelistedReport:
    """Add to the store the companies on the source's delisted list on the three US exchanges: register them as securities
    (last_date is the last day with a price),
    fetch prices from first up to the delisting, splits and dividends, market cap, quarterly and annual statements,
    announcements, ratings, sectors, and write delistings.
    Only companies delisted on or after first, and only common stock (excluding ADRs): ETFs, funds, preferred and
    warrants are not. Progress is recorded in raw/_delisted.json, so it can resume."""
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
        cand, report.skipped = candidates(listing, current, today, since=first)
        if only is not None:
            cand = [x for x in cand if x["symbol"] in set(only)]
        report.listed = len(cand) + report.skipped.get("symbol now used by another security", 0)
        todo = [x for x in cand if x["symbol"] not in done]
        log(f"Delisted list: {len(listing):,} entries, {len(cand):,} candidates on the three US exchanges since {first}, "
            f"{len(todo):,} not done yet")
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
        quarters = -(-(last - first).days // 91) + EXTRA_QUARTERS          # as the first load asks
        for freq, limit in (("Q", quarters), ("A", quarters // 4 + 1)):
            fresh, _ = source.statements(symbols, freq, limit)
            ctx.write("statements", _known_by(ctx, fresh))
        seed = pd.DataFrame(columns=["sid", "date", "shares"]) if "market_caps" in source.datasets else \
            prices.statement_shares(ctx.read("statements", where="sid in (select unnest(?::integer[]))",
                                             params=[list(symbols.values())]), splits)   # no caps: statement shares x close
        ctx.write("market_cap", prices.cap_rows(caps, px, splits, seed))
        for dataset in ("earnings", "ratings"):
            if dataset in source.datasets:
                rows, _ = getattr(source, dataset)(symbols)
                ctx.write(dataset, _known_by(ctx, rows))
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


def _known_by(ctx: Context, df: pd.DataFrame) -> pd.DataFrame:
    """Keep only rows knowable before the last day of existing data: later ones belong to the daily update."""
    last = ctx.store.info("calendar")["max_date"]
    return df[pd.to_datetime(df["known_date"]) <= pd.Timestamp(last)] if len(df) and last else df
