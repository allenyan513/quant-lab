"""Fill a laptop's data/ from FMP with the user's own key, and keep it up to date: what `ql data update` runs.

The first time (data/ empty), in stages, each resumable:
  1. load       the last LOAD_YEARS of history for every listed security (quantlab/data/load.py): usable data within the hour
  2. backfill   the rest back to `first`, and the tables only backfill fetches: annual statements, earnings dates,
                analyst ratings, sectors (quantlab/data/backfill.py)
  3. delisted   companies delisted since `first`, so backtests don't see only the survivors (backfill.add_delisted)
  4. french     the Fama-French factors (Ken French's site, not FMP)
  5. features   the daily feature grid from `first` + FEATURE_LEAD_YEARS (lookbacks need the years before)
Which stages are done, and the range, are in <data>/raw/_setup.json: a rerun (after Ctrl-C, a lost connection, a
sleeping laptop) skips them, and the stage it stopped in continues from its own progress file.

Afterwards (data/ loaded): catch_up brings the data to the latest settled close (update.update) and builds the features
of the days since.

The November 2026 load took the same route (3 years, then the backfill): it fetches prices once, and statements and
splits twice (load and backfill each ask), about 21 calls per security against 16 for one pass from 2006, in exchange
for using load() and backfill() as they are, tested.
"""
import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from quantlab.core.errors import DataCheckFailed, QuantLabError
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data import load as loader
from quantlab.data import lock, mirror
from quantlab.data.backfill import add_delisted, backfill
from quantlab.data.fmp import FmpClient, Restricted
from quantlab.data.store import Store, updated_through

FIRST = date(2006, 1, 1)            # where the history starts by default (what QuantLab's own studies use)
LOAD_YEARS = 3                      # stage 1 covers this many years before the last close
FEATURE_LEAD_YEARS = 2              # features start this long after the data: 12-month lookbacks and 12 quarters of SUE
MIN_YEARS = 3                       # the shortest history `first` may ask for
CALLS_PER_SECURITY = 21             # load 8 + backfill 13 (counted in the ingesters, 2026-12-14)
DELISTED_ESTIMATE = 2600            # companies delisted since 2006 that the November load added (2,570 delistings rows)
CALLS_PER_DELISTED = 12             # profile, prices, actions, caps, statements, annual, earnings, ratings
DELISTED_LIST_CALLS = 175           # FMP's delisted list, 100 a page: 17,315 entries on 2026-12-14
MB_PER_SECURITY = 0.25              # tables only: 1.7 GB for 8,171 securities over 2006-2026
FEATURES_GB_PER_YEAR = 0.28         # the daily grid: 5.2 GB for 2008-2026
MAX_MISSED, MAX_MISSED_SHARE = 10, 0.02       # more misses than this after a second pass: an outage, not FMP's gaps
STAGES = ("load", "backfill", "delisted", "french", "features")
PROBE = "AAPL"                      # a security every plan covers


@dataclass
class Estimate:
    first: date
    last: date
    securities: int                 # listed now, plus the benchmark ETFs
    delisted: int
    calls: int
    rate: int                       # calls per minute
    disk_gb: float

    @property
    def hours(self) -> float:
        return self.calls / self.rate / 60


@dataclass
class Progress:
    """<data>/raw/_setup.json: {"first", "last", "only", "done": [stages], "feature_years": [years written]}."""
    path: Path
    first: date
    last: date
    only: list[str] | None = None
    done: list[str] = field(default_factory=list)
    feature_years: list[int] = field(default_factory=list)

    @classmethod
    def read(cls, root) -> "Progress | None":
        path = Path(root) / "raw" / "_setup.json"
        if not path.exists():
            return None
        d = json.loads(path.read_text())
        return cls(path, date.fromisoformat(d["first"]), date.fromisoformat(d["last"]), d.get("only"),
                   d.get("done", []), d.get("feature_years", []))

    @property
    def finished(self) -> bool:
        return all(s in self.done for s in STAGES)

    def mark(self, stage: str | None = None, year: int | None = None) -> None:
        if stage and stage not in self.done:
            self.done.append(stage)
        if year is not None and year not in self.feature_years:
            self.feature_years.append(year)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"first": self.first.isoformat(), "last": self.last.isoformat(), "only": self.only,
                                         "done": self.done, "feature_years": sorted(self.feature_years)}))


def state(settings: Settings) -> str:
    """What `ql data update` would do: "first" (nothing here), "resume" (a first load stopped midway), "fake" (data/ holds
    the fake data), "catch_up" (loaded: bring it up to date)."""
    root = Path(settings.data_root)
    p = Progress.read(root)
    if p is not None and not p.finished:
        return "resume"
    if not (root / "CURRENT").exists():
        return "first"
    if p is None and any(v["note"].startswith("Fake data") for v in Store.versions(root)):
        return "fake"
    return "catch_up"


def client(settings: Settings, fmp: FmpClient | None = None) -> FmpClient:
    """The first load's FMP client: no traffic limit (the 10 GB a day guard would stop it halfway)."""
    return fmp or FmpClient(settings.fmp_api_key, settings.fmp_rate, None)


def check_own_data(settings: Settings) -> None:
    """A laptop whose data/ is a copy of a master (QUANTLAB_DATA_ORIGIN) gets its data from that master, not from FMP."""
    if mirror.enabled(settings):
        raise QuantLabError("QUANTLAB_DATA_ORIGIN is set: data/ is a copy of that master, filled by the master's own pipeline",
                            fix="delete QUANTLAB_DATA_ORIGIN from .env to keep your own data")


def check_first(first: date, last: date) -> None:
    if first > last - timedelta(days=365 * MIN_YEARS):
        raise QuantLabError(f"--from {first} leaves less than {MIN_YEARS} years before {last}",
                            fix=f"use --from {last.year - MIN_YEARS} or earlier: the features look back up to 3 years")


def probe(fmp: FmpClient, first: date) -> None:
    """A few cheap calls before hours of them: the key works, the plan has every endpoint the load uses, and its history
    reaches `first`. Raises QuantLabError with what to do."""
    calls = [("profile", {"symbol": PROBE}),
             ("income-statement", {"symbol": PROBE, "period": "quarter", "limit": "1"}),
             ("historical-market-capitalization", {"symbol": PROBE, "from": "2024-01-02", "to": "2024-01-31"}),
             ("earnings", {"symbol": PROBE, "limit": "1"}),
             ("grades", {"symbol": PROBE}),
             ("delisted-companies", {"page": "0", "limit": "1"})]
    for endpoint, params in calls:
        try:
            fmp.get(endpoint, **params)
        except Restricted:
            raise QuantLabError(f"Your FMP plan does not include {endpoint}, which the load needs",
                                fix="see which plan includes it on financialmodelingprep.com (QuantLab is built on the Premium plan)") from None
        except QuantLabError as e:
            text = str(e)
            if "Invalid API KEY" in text or "401" in text or "403" in text:
                raise QuantLabError("FMP refused the key in QUANTLAB_FMP_API_KEY", fix="check the key in .env") from None
            raise
    spy = fmp.get("historical-price-eod/non-split-adjusted", symbol="SPY", **{"from": first.isoformat(),
                                                                                  "to": (first + timedelta(days=31)).isoformat()})
    if not spy:
        raise QuantLabError(f"Your FMP plan has no prices for {first}: its history starts later",
                            fix="pass a later --from (try the year your plan's history starts)")


def estimate(fmp: FmpClient, first: date, last: date, only: list[str] | None = None) -> Estimate:
    """Count today's listed securities (a few calls) and turn the count into calls, hours and disk."""
    from quantlab.data.ingest import BENCHMARKS, ETFS, securities  # lazy: loads pandas
    if only is not None:
        n, gone = len(set(only) | set(BENCHMARKS)), 0
    else:
        n = len(set(securities.fetch_listing(fmp)["symbol"]) | set(BENCHMARKS) | set(ETFS))
        gone = round(DELISTED_ESTIMATE * min(1.0, (last - first).days / (last - FIRST).days))
    years = max(0.0, (last - first).days / 365.25 - FEATURE_LEAD_YEARS)
    disk = (n + gone) * MB_PER_SECURITY / 1024 + years * FEATURES_GB_PER_YEAR * (1 if only is None else 0.01)
    calls = n * CALLS_PER_SECURITY + gone * CALLS_PER_DELISTED + DELISTED_LIST_CALLS
    return Estimate(first, last, n, gone, calls, fmp.rate, round(disk, 1))


def first_load(settings: Settings, first: date = FIRST, last: date | None = None, only: list[str] | None = None, *,
               fmp: FmpClient | None = None, french_get=None, log=print) -> str:
    """Run (or resume) the stages above into settings.data_root. Returns the data version. only: these symbols alone, for
    a trial. french_get: how to download the Fama-French files (None: skip them, as tests do)."""
    root = Path(settings.data_root)
    check_own_data(settings)
    p = Progress.read(root)
    if p is None:
        last = last or loader.last_settled_session()
        check_first(first, last)
        p = Progress(root / "raw" / "_setup.json", first, last, only)
        p.mark()
    else:
        log(f"Resuming the first load ({p.first} to {p.last}); done: {', '.join(p.done) or 'nothing yet'}")
    fmp = client(settings, fmp)
    load_first = max(p.first + timedelta(days=365), p.last - timedelta(days=round(365.25 * LOAD_YEARS)))
    with lock.held(settings) as got:
        if not got:
            raise QuantLabError("Another QuantLab job is writing data/ (its lock is data/.lock)", fix="wait for it, then run again")
        if "load" not in p.done:
            log(f"\n[1/5] Load {load_first} to {p.last}")
            loader.load(root, settings, load_first, p.last, p.only, fmp=fmp, log=log)
            p.mark("load")
        if "backfill" not in p.done:
            log(f"\n[2/5] Backfill to {p.first}")
            r = backfill(root, settings, p.first, fmp=fmp, only=p.only, log=log)
            if r.failed:                       # its progress file skips what is done: a second pass asks only for the misses
                log(f"  Trying the {len(set(r.failed))} that could not be fetched once more")
                r = backfill(root, settings, p.first, fmp=fmp, only=p.only, log=log)
            _give_up_or_go_on("backfill", set(r.failed), root, log)
            p.mark("backfill")
        if "delisted" not in p.done:
            log(f"\n[3/5] Companies delisted since {p.first}")
            r = add_delisted(root, settings, p.first, fmp=fmp, only=p.only, log=log)
            added = r.added
            if r.left:
                r = add_delisted(root, settings, p.first, fmp=fmp, only=p.only, log=log)
                added += r.added
            _give_up_or_go_on("delisted stage", r.left, root, log)
            log(f"  {added:,} added")
            p.mark("delisted")
        if "french" not in p.done:
            if french_get is not None:
                log("\n[4/5] Fama-French factors")
                _french(root, french_get)
            p.mark("french")
        if "features" not in p.done:
            start = date(p.first.year + FEATURE_LEAD_YEARS, 1, 1)
            log(f"\n[5/5] Features from {start}, one year at a time")
            build_features(root, start, set(p.feature_years), on_year=lambda y: p.mark(year=y), log=log)
            p.mark("features")
    log(f"\nDone: {fmp.calls:,} calls, {fmp.bytes / 1e9:,.1f} GB from FMP this run")
    if fmp.rate < settings.fmp_rate:
        log(f"FMP asked us to slow down: {fmp.rate} calls a minute by the end (your plan's limit)")
    return Store(root).version


def _give_up_or_go_on(stage: str, missed, root, log) -> None:
    """A few securities FMP has no data for are a fact of FMP (logged, then on); many are an outage (FMP down, the network
    gone, a sleeping laptop): stop, so the stage stays undone and a rerun continues it."""
    n = missed if isinstance(missed, int) else len(missed)
    if n > max(MAX_MISSED, MAX_MISSED_SHARE * len(Store(root).read("securities", ["sid"]))):
        raise QuantLabError(f"The {stage} could not fetch {n:,} securities: FMP or the network is failing",
                            fix="run the same command again later: it continues where it stopped")
    if n:
        names = "" if isinstance(missed, int) else f": {', '.join(sorted(missed)[:8])}"
        log(f"  {n} could not be fetched (FMP has no data for them){names}")


def build_features(root, start: date, skip: set[int] = frozenset(), on_year=lambda y: None, log=print) -> None:
    """The daily grid (and the monthly rows it holds) from start to the grading day after the data's last close, one
    commit per year. Years in skip are already written."""
    from quantlab.data.portal import DataPortal  # lazy: loads pandas
    from quantlab.features import api as features  # lazy: loads pandas
    store = Store(root)
    through = updated_through(store)
    end = cal.next_session(through) if through else None
    days = cal.sessions_between(start, end) if end and start <= end else []
    for year in sorted({d.year for d in days} - set(skip)):
        part = [d for d in days if d.year == year]
        store = Store(root)
        portal = DataPortal(store)
        df = features.with_month_rows(portal, features.build_features(portal, part, grid="D"))
        version = features.write_features(store, df, note=f"features {part[0]}..{part[-1]} (D)")
        on_year(year)
        log(f"  {year}: {len(part)} days, {len(df):,} rows (data version {version})")


def catch_up(settings: Settings, day: date | None = None, *, fmp: FmpClient | None = None, log=print):
    """Bring loaded data to the close of `day` (default: the last settled close) and build the features since.
    Returns the update report, or None when the data was already there. Raises DataNotReady / DataCheckFailed from
    update()."""
    from quantlab.data.quality import FileReviews, record_issues  # lazy: loads pandas
    from quantlab.data.update import update  # lazy: loads pandas
    root = Path(settings.data_root)
    day = day or loader.last_settled_session()
    store = Store(root)
    report = None
    with lock.held(settings) as got:
        if not got:
            raise QuantLabError("Another QuantLab job is writing data/ (its lock is data/.lock)", fix="wait for it, then run again")
        if (updated_through(store) or date.min) < day:
            try:
                report = update(store, day, settings, FileReviews(settings), fmp=fmp, log=log)
            except DataCheckFailed as e:
                record_issues(settings, e.issues)
                raise
            record_issues(settings, report.issues)
        have = _features_through(root)
        if have:
            start = cal.next_session(have)
        else:
            start = date(date.fromisoformat(Store(root).info("calendar")["min_date"]).year + FEATURE_LEAD_YEARS, 1, 1)
        build_features(root, start, log=log)
    return report


def _features_through(root) -> date | None:
    store = Store(root)
    if not store.has("features"):
        return None
    i = store.info("features")
    return date.fromisoformat(i["max_date"]) if i.get("max_date") else None


def _french(root, get) -> None:
    from quantlab.data.ingest import Context, french  # lazy: loads pandas
    store = Store(root)
    txn = store.begin(note=f"Fama-French factors ({updated_through(store)})")
    try:
        french.ingest(Context(store=store, txn=txn, fmp=None, day=updated_through(store)), get)
        txn.commit()
    except BaseException:
        txn.abort()
        raise
