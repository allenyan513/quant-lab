"""Fill a laptop's data/ from a data source (FMP with the user's own key), and keep it up to date: what `ql data update`
runs.

The first time (data/ empty), the last `years` of history (default DEFAULT_YEARS), in stages, each resumable:
  1. load       every listed security, every table, in one pass (quantlab/data/load.py)
  2. delisted   companies delisted since the start, so backtests don't see only the survivors (quantlab/data/delisted.py)
  3. french     the Fama-French factors (Ken French's site, not the data source)
  4. features   the daily feature grid, from FEATURE_LEAD_DAYS after the start (lookbacks need the year before)
Which stages are done, and the range, are in <data>/raw/_setup.json: a rerun (after Ctrl-C, a lost connection, a
sleeping laptop) skips them, and the stage it stopped in continues from its own progress file. More years later means a
new data/: history is not extended backwards.

Afterwards (data/ loaded): catch_up brings the data to the latest settled close (update.update) and builds the features
of the days since.

The number of years changes the disk more than the time: FMP returns about 19 years of prices in one call, so a call
per table per security covers 5 years or 19 alike.
"""
import json
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

from quantlab.core.errors import DataCheckFailed, QuantLabError
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data import load as loader
from quantlab.data import lock, mirror, providers
from quantlab.data.delisted import add_delisted
from quantlab.data.providers.base import Provider
from quantlab.data.store import Store, updated_through

DEFAULT_YEARS = 5                   # short enough to download in an afternoon and start using
MIN_YEARS = 2                       # one year of lookback, at least one of features
FEATURE_LEAD_DAYS = 366             # features start this long after the data: 12-month lookbacks (the 12 quarters of SUE
                                    # come from statements the load fetches from before the start)
DELISTED_PER_YEAR = 130             # companies delisted per year: 2,570 delistings rows over 2006-2026 in the November load
MB_PER_SECURITY_YEAR = 0.0125       # tables only: 1.7 GB for 8,171 securities over 20 years
FEATURES_GB_PER_YEAR = 0.28         # the daily grid: 5.2 GB for 2008-2026
MAX_MISSED, MAX_MISSED_SHARE = 10, 0.02       # more misses than this after a second pass: an outage, not the source's gaps
STAGES = ("load", "delisted", "french", "features")


def start_of(years: float, last: date) -> date:
    """Where `years` of history before `last` begins."""
    return last - timedelta(days=round(365.25 * years))


def features_from(first: date) -> date:
    """The first day the features are built for, when the data starts at first."""
    return first + timedelta(days=FEATURE_LEAD_DAYS)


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


def open_source(settings: Settings, name: str | None = None) -> Provider:
    """The first load's data source (name: one of providers.SOURCES; default the one data/ started with, else FMP), with
    no traffic limit (the 10 GB a day guard would stop it halfway)."""
    return providers.connect(settings, name, budget=False)


def check_own_data(settings: Settings) -> None:
    """In cloud mode data/ is a copy of the master (QUANTLAB_DATA_ORIGIN) and gets its data from it, not from FMP."""
    if mirror.enabled(settings):
        raise QuantLabError("QUANTLAB_MODE is cloud: data/ is a copy of the master copy, filled by the cloud's own pipeline",
                            fix="leave QUANTLAB_MODE and QUANTLAB_DATA_ORIGIN out of .env to keep your own data")


def check_years(years: float) -> None:
    if years < MIN_YEARS:
        raise QuantLabError(f"--years {years:g} is too short",
                            fix=f"use --years {MIN_YEARS} or more: the features look back a year before their first day")


def probe(src: Provider, first: date) -> None:
    """A few cheap requests before hours of them (the source says what it checks). Raises QuantLabError with what to do."""
    src.probe(first)


def estimate(src: Provider, first: date, last: date, only: list[str] | None = None) -> Estimate:
    """Count today's listed securities (a few calls) and turn the count into calls, hours and disk."""
    from quantlab.data.ingest import BENCHMARKS, ETFS  # lazy: loads pandas
    if only is not None:
        n, gone = len(set(only) | set(BENCHMARKS)), 0
    else:
        n = len(set(src.listing()["symbol"]) | set(BENCHMARKS) | set(ETFS))
        gone = round(DELISTED_PER_YEAR * (last - first).days / 365.25)
    years = (last - first).days / 365.25
    grid = max(0.0, (last - features_from(first)).days / 365.25)
    disk = (n + gone) * years * MB_PER_SECURITY_YEAR / 1024 + grid * FEATURES_GB_PER_YEAR * (1 if only is None else 0.01)
    return Estimate(first, last, n, gone, src.estimate_calls(n, gone, first, last), src.rate, round(disk, 1))


def first_load(settings: Settings, years: float = DEFAULT_YEARS, last: date | None = None,
               only: list[str] | None = None, *, source: Provider | None = None, french_get=None, log=print) -> str:
    """Run (or resume) the stages above into settings.data_root: the `years` before `last` (default: the last settled
    close). Returns the data version. A resume keeps the range it started with. only: these symbols alone, for a trial. source: where the data comes from (default: open_source); recorded in data/source.json, so a resume and every
    later update ask the same one. french_get: how to download the Fama-French files (None: skip them, as tests do)."""
    root = Path(settings.data_root)
    check_own_data(settings)
    p = Progress.read(root)
    if p is None:
        check_years(years)
        last = last or loader.last_settled_session()
        p = Progress(root / "raw" / "_setup.json", start_of(years, last), last, only)
        p.mark()
    else:
        log(f"Resuming the first load ({p.first} to {p.last}); done: {', '.join(p.done) or 'nothing yet'}")
    src = source or open_source(settings)
    if providers.recorded(settings) is None:
        providers.record(settings, src.name)
    with lock.held(settings) as got:
        if not got:
            raise QuantLabError("Another QuantLab job is writing data/ (its lock is data/.lock)", fix="wait for it, then run again")
        if "load" not in p.done:
            log(f"\n[1/4] Load {p.first} to {p.last}")
            loader.load(root, settings, p.first, p.last, p.only, source=src, log=log)
            p.mark("load")
        if "delisted" not in p.done:
            log(f"\n[2/4] Companies delisted since {p.first}")
            r = add_delisted(root, settings, p.first, source=src, only=p.only, log=log)
            added = r.added
            if r.left:
                r = add_delisted(root, settings, p.first, source=src, only=p.only, log=log)
                added += r.added
            _give_up_or_go_on("delisted stage", r.left, root, log)
            log(f"  {added:,} added")
            p.mark("delisted")
        if "french" not in p.done:
            if french_get is not None:
                log("\n[3/4] Fama-French factors")
                _french(root, french_get)
            p.mark("french")
        if "features" not in p.done:
            _settle(settings, root, log)
            start = features_from(p.first)
            log(f"\n[4/4] Features from {start}, one year at a time")
            build_features(root, start, set(p.feature_years), on_year=lambda y: p.mark(year=y), log=log)
            p.mark("features")
    log(f"\nDone: {src.calls:,} calls, {src.bytes / 1e9:,.1f} GB from {src.title} this run")
    if src.rate and src.rate < settings.fmp_rate:
        log(f"{src.title} asked us to slow down: {src.rate} calls a minute by the end (your plan's limit)")
    return Store(root).version


def _settle(settings: Settings, root: Path, log) -> None:
    """Leave every suspect value of the history out (marked unjudged) and put the verdicts in the data before any
    feature is built (quantlab/data/settle.py). Done once: a resume finds it swept."""
    from quantlab.data import settle  # lazy: loads pandas
    from quantlab.data.quality import FileReviews  # lazy: loads pandas
    store = Store(root)
    reviews, done = settle.sweep(settings, store, FileReviews(settings), log)
    if done.total:
        settle.commit(store, reviews)


def _give_up_or_go_on(stage: str, missed, root, log) -> None:
    """A few securities the source has no data for are a fact of the source (logged, then on); many are an outage (the
    source down, the network gone, a sleeping laptop): stop, so the stage stays undone and a rerun continues it."""
    n = missed if isinstance(missed, int) else len(missed)
    if n > max(MAX_MISSED, MAX_MISSED_SHARE * len(Store(root).read("securities", ["sid"]))):
        raise QuantLabError(f"The {stage} could not fetch {n:,} securities: the data source or the network is failing",
                            fix="run the same command again later: it continues where it stopped")
    if n:
        names = "" if isinstance(missed, int) else f": {', '.join(sorted(missed)[:8])}"
        log(f"  {n} could not be fetched (the source has no data for them){names}")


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


def catch_up(settings: Settings, day: date | None = None, *, source: Provider | None = None, log=print,
             fresh: bool = False):
    """Bring loaded data to the close of `day` (default: the last settled close) and build the features since.
    Returns the update report, or None when the data was already there. Raises DataNotReady / DataCheckFailed from
    update()."""
    from quantlab.data.quality import FileReviews, record_checks, record_issues  # lazy: loads pandas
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
                report = update(store, day, settings, FileReviews(settings), source=source, log=log, fresh=fresh)
            except DataCheckFailed as e:                # kept beside the data, as the daily pipeline keeps them:
                record_checks(settings, day, e.checks)       # ql admin data blocked and ql data review read them
                record_issues(settings, e.issues)
                raise
            record_checks(settings, report.day, report.checks, report.version)
            record_issues(settings, report.issues)
        have = _features_through(root)
        if have:
            start = cal.next_session(have)
        else:
            start = features_from(date.fromisoformat(Store(root).info("calendar")["min_date"]))
        build_features(root, start, log=log)
    return report


def behind(settings: Settings, day: date) -> bool:
    """Whether catch_up(day) has something to do: the data ends before day, or its features were not built (a run stopped
    between the two)."""
    through = updated_through(Store(settings.data_root))
    if through is None or through < day:
        return True
    have = _features_through(settings.data_root)
    return have is None or have < cal.next_session(through)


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
        french.ingest(Context(store=store, txn=txn, source=None, day=updated_through(store)), get)
        txn.commit()
    except BaseException:
        txn.abort()
        raise
