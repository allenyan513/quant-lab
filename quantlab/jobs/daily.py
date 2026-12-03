"""The daily pipeline.

    (1) update data (data.update; (2) the checks run inside it, before it commits) -> suspects (precomputed for the review page)
    -> (3) build the features table for grading day D -> coverage (precomputed for the feature page)
    -> (4) daily results: each strategy with outputs on (outputs.enabled in strategies/*/config.json) runs for that day; the result goes to
    results/<strategy id>/<date>.json in the bucket (quantlab/live/outputs.py). That file is the platform's only output.
    -> (5) paper trading: each strategy with paper_trade.enabled is run forward on simulated money up to D's open (quantlab/live/paper.py);
    the day just closed goes to paper/<strategy id>/<account>/<day>.json. Strategies switched off get their running account ended.

This module only decides "what order to call things in, what to do on failure, and what to record". What each step actually does is a function in
another module, injected through Deps: the real ones in steps.real_deps(settings), fakes in tests.

Why this is enough:
- Idempotent: each step first checks whether it is already done (data updated, D in the features table, the result file written) and skips if so.
  So the pipeline can be triggered as often as you like.
- Retry: there is no retry logic. The schedule fires every 30 minutes and each run only does the steps that have not succeeded yet.
- Mutual exclusion: one database lock. If it cannot be taken (the previous run is still going) exit at once with state busy.
  Once it is taken, any record still "running" belongs to a run that died, and is closed as failed (core.runs.close_abandoned).
- One strategy failing does not affect the others.
- A strategy failed: the state of this run is failed and the next trigger retries. If its file is still missing at the deadline, the watchdog
  (watchdog.py) alerts.
"""
import json
import time
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, field
from datetime import date, datetime
from typing import Any, Literal

from quantlab.contracts.errors import DataCheckFailed, DataNotReady
from quantlab.core import NY, runs
from quantlab.core.db import advisory_lock
from quantlab.core.log import log
from quantlab.core.settings import Settings
from quantlab.data.calendar import grading_day, is_session, prev_session

from . import alerts

PIPELINE_LOCK = 7_310_002            # one database lock: only one pipeline at a time (also the lock for writing the data warehouse; maintenance jobs use the same one)
NO_MODEL = "-"                       # model_version value in the run records of data update and feature build (and of a strategy with no version)


@dataclass
class Deps:
    """Everything the pipeline uses. Real ones in steps.real_deps(settings); fakes in tests.

    connect          () -> context manager for a database connection (one transaction)
    open_store       () -> current version of the data directory (re-reads CURRENT on every call)
    updated_through  (store) -> the trading day the data is updated through
    update_data      (store, day) -> UpdateReport (data.update; may raise DataNotReady, DataCheckFailed)
    record_checks    (conn, day, checks, data_version) -> None (writes data_checks)
    record_issues    (conn, issues) -> int (writes data_issues)
    has_features     (store, as_of) -> whether the features table has the day as_of (grid = D)
    build_features   (store, as_of) -> new data version (build_features + write_features of features.api)
    output_strategies  () -> strategies with outputs on (outputs.output_strategies)
    has_result       (strategy, as_of) -> whether results/<id>/<as_of>.json exists (locally or in the bucket)
    produce          (store, strategy, as_of) -> (state, detail) (outputs.produce: run one day, write the result file)
    record_flags     (conn, store) -> {kind: row count} (quality.precompute_flags: precompute the suspicious values of the admin review page); None = skip
    record_coverage  (conn, store, as_of) -> number of features (features.coverage.precompute: coverage on the feature library page); None = skip
    paper_strategies () -> strategies with paper_trade.enabled (paper.paper_strategies); None = no paper step
    paper_step       (store, strategy, as_of) -> (state, detail) (paper.step: replay the segment, write the new days)
    paper_has_day    (strategy, as_of) -> whether the running account already stored the day before as_of (paper.has_day)
    paper_close_off  () -> ids whose running account was ended because paper was switched off (paper.close_off); None = skip
    """
    settings: Settings
    connect: Callable[[], AbstractContextManager]
    open_store: Callable[[], Any]
    updated_through: Callable[[Any], date | None]
    update_data: Callable[[Any, date], Any]
    record_checks: Callable[..., None]
    record_issues: Callable[..., int]
    has_features: Callable[[Any, date], bool]
    build_features: Callable[[Any, date], str]
    output_strategies: Callable[[], list]
    has_result: Callable[[Any, date], bool]
    produce: Callable[..., tuple[str, str]]
    now: Callable[[], datetime] = field(default=lambda: datetime.now(NY))
    record_flags: Callable[..., dict] | None = None
    record_coverage: Callable[..., int] | None = None
    paper_strategies: Callable[[], list] | None = None
    paper_step: Callable[..., tuple[str, str]] | None = None
    paper_has_day: Callable[[Any, date], bool] | None = None
    paper_close_off: Callable[[], list] | None = None


@dataclass
class Outcome:
    as_of: date                      # grading day D
    data_day: date                   # whose close is used (the trading day before D)
    state: Literal["done", "waiting", "failed", "busy"]
    steps: list[dict]                # each step: {"name", "state", "detail", "seconds"}
    seconds: float = 0.0

    def exit_code(self) -> int:
        """done, waiting, busy = 0; failed = 1."""
        return 1 if self.state == "failed" else 0

    def to_json(self) -> str:
        """One line printed at the end (easy to search for jobs.daily.outcome in Cloud Run logs)."""
        body = {"severity": "ERROR" if self.state == "failed" else "INFO", "message": "jobs.daily.outcome",
                **asdict(self)}
        return json.dumps(body, ensure_ascii=False, default=str)


def run(deps: Deps, as_of: date | None = None) -> Outcome:
    """Run the pipeline once. as_of=None: the next trading day (calendar.grading_day).
    as_of is a past day: backfill that day (the data step is skipped; features and results use the data known at that time)."""
    started = time.monotonic()
    as_of = as_of or grading_day(deps.now())
    if not is_session(as_of):
        raise ValueError(f"{as_of} is not a trading day")
    data_day = prev_session(as_of)
    steps: list[dict] = []

    def done(state):
        out = Outcome(as_of, data_day, state, steps, round(time.monotonic() - started, 1))
        log("jobs.daily.done", severity="ERROR" if state == "failed" else "INFO", as_of=as_of, state=state)
        return out

    with deps.connect() as lock_conn, advisory_lock(lock_conn, PIPELINE_LOCK) as got:
        if not got:
            log("jobs.daily.busy", as_of=as_of)
            return done("busy")
        log("jobs.daily.start", as_of=as_of, data_day=data_day)
        _close_abandoned(deps)

        # (1) update data (including (2) checks: update runs the checks itself before committing)
        state = _data_step(deps, data_day, steps)
        if state != "done":
            return done(state)
        _flags_step(deps, steps)

        # (3) features
        if not _features_step(deps, as_of, steps):
            return done("failed")
        _coverage_step(deps, as_of, steps)

        # (4) daily results (the platform's output): every live strategy runs this day. On failure this run counts as failed and the next trigger retries
        failed = _results_step(deps, as_of, steps)

        # (5) paper trading: only forward, so only for the day that is due now (a backfill of a past day leaves it alone)
        if as_of == grading_day(deps.now()):
            failed = _paper_step(deps, as_of, steps) or failed
        return done("failed" if failed else "done")


# -- each step --

def _data_step(deps: Deps, data_day: date, steps: list[dict]) -> Literal["done", "waiting", "failed"]:
    t0 = time.monotonic()
    store = deps.open_store()
    through = deps.updated_through(store)
    if through is not None and through >= data_day:
        _step(steps, "data", "skipped", f"already updated through {through}", t0)
        return "done"
    s = deps.settings
    with deps.connect() as conn:
        run_id, attempt = runs.start(conn, "data", data_day, NO_MODEL, "primary", code_version=s.code_version,
                                     data_version=store.version)
    log("jobs.daily.data.start", day=data_day, attempt=attempt, base=store.version)
    try:
        report = deps.update_data(store, data_day)
    except DataNotReady as e:                       # FMP is not complete yet: not a failure, no alert, the next trigger retries
        _finish(deps, run_id, "data_not_ready", e)
        _step(steps, "data", "waiting", str(e), t0)
        return "waiting"
    except DataCheckFailed as e:                    # blocking check failed: record the results, alert, stop here
        _save(deps, deps.record_checks, data_day, e.checks, None)
        if getattr(e, "issues", None):                # record the issues found even though nothing was committed (the same unhandled issue is not recorded twice)
            _save(deps, deps.record_issues, e.issues)
        _finish(deps, run_id, "data_check_failed", e)
        if not _failed_before(deps, data_day, "data_check_failed"):   # retries every 30 minutes: alert only once per day
            alerts.fire("data_check_failed", f"Data checks for {data_day} failed: {_failed_checks(e.checks)}. "
                                             f"Data was not committed and no results will be written. See .claude/rules/deploy.md")
        _step(steps, "data", "failed", str(e), t0)
        return "failed"
    except Exception as e:  # noqa: BLE001 -- any other error: record it, the next trigger retries
        _finish(deps, run_id, _error_kind(e), e)
        _step(steps, "data", "failed", f"{type(e).__name__}: {e}", t0)
        return "failed"
    _save(deps, deps.record_checks, data_day, report.checks, report.version)
    if getattr(report, "issues", None):
        _save(deps, deps.record_issues, report.issues)
    with deps.connect() as conn:
        runs.note(conn, run_id, data_version=report.version, data_through=report.day)
        runs.succeed(conn, run_id)
    warn = sum(1 for c in report.checks if not c.ok)
    _step(steps, "data", "done", f"version {report.version}; FMP {report.fmp_calls} calls, "
                                 f"{report.fmp_bytes / 1e6:.1f} MB; {warn} check(s) with warnings; "
                                 f"{len(getattr(report, 'issues', []) or [])} issue(s) to review", t0,
          fmp_calls=report.fmp_calls, fmp_bytes=report.fmp_bytes)
    return "done"


def _flags_step(deps: Deps, steps: list[dict]) -> None:
    """Precompute the suspicious values of the admin review page into the database (data_flags) so the page just reads them, instead of downloading and computing on a cold instance.
    If it cannot be computed, only one log line is written: the page computes them itself and the results are not affected."""
    if deps.record_flags is None:
        return
    t0 = time.monotonic()
    try:
        store = deps.open_store()
        with deps.connect() as conn:
            got = deps.record_flags(conn, store)
    except Exception as e:  # noqa: BLE001
        log("jobs.daily.flags_failed", severity="WARNING", error=f"{type(e).__name__}: {e}")
        _step(steps, "suspects", "failed", f"{type(e).__name__}: {e} (results not affected; the review page computes it on demand)", t0)
        return
    detail = ", ".join(f"{k} {n} rows" for k, n in got.items())
    _step(steps, "suspects", "done" if got else "skipped", f"suspect values for the review page computed: {detail}" if got else "already computed for this data", t0)


def _coverage_step(deps: Deps, as_of: date, steps: list[dict]) -> None:
    """Precompute the coverage of the feature library page into the database (feature_coverage). If it cannot be computed, only one log line is written: the console computes it itself and the results are not affected."""
    if deps.record_coverage is None:
        return
    t0 = time.monotonic()
    try:
        store = deps.open_store()
        with deps.connect() as conn:
            n = deps.record_coverage(conn, store, as_of)
    except Exception as e:  # noqa: BLE001
        log("jobs.daily.coverage_failed", severity="WARNING", error=f"{type(e).__name__}: {e}")
        _step(steps, "coverage", "failed", f"{type(e).__name__}: {e} (results not affected; the console computes it on demand)", t0)
        return
    _step(steps, "coverage", "done" if n else "skipped", f"feature coverage computed: {n} features" if n else "no features yet", t0)


def _results_step(deps: Deps, as_of: date, steps: list[dict]) -> bool:
    """Run every live strategy for this day and write the result files. A day already written is skipped without a run record;
    otherwise one run record per try (job_runs: product = strategy id, model_version = its version). Returns "whether anything failed"."""
    t0 = time.monotonic()
    try:
        todo = deps.output_strategies()
        store = deps.open_store()
    except Exception as e:  # noqa: BLE001
        _step(steps, "results", "failed", f"{type(e).__name__}: {e}", t0)
        return True
    s = deps.settings
    failed = False
    for strategy in todo:
        t0 = time.monotonic()
        name = f"results:{strategy.id}"
        try:
            if deps.has_result(strategy, as_of):
                _step(steps, name, "skipped", f"results/{strategy.id}/{as_of}.json already exists", t0)
                continue
        except Exception as e:  # noqa: BLE001 -- cannot tell (bucket unreachable): try to produce; produce checks again
            log("jobs.daily.has_result_failed", severity="WARNING", strategy=strategy.id, error=f"{type(e).__name__}: {e}")
        with deps.connect() as conn:
            run_id, _ = runs.start(conn, strategy.id, as_of, getattr(strategy, "version", None) or NO_MODEL, "primary",
                                   code_version=s.code_version, data_version=store.version)
        try:
            state, detail = deps.produce(store, strategy, as_of)
        except Exception as e:  # noqa: BLE001 -- one strategy failing does not affect the others
            _finish(deps, run_id, _results_error_kind(e), e)
            _step(steps, name, "failed", f"{type(e).__name__}: {e}", t0)
            failed = True
            continue
        with deps.connect() as conn:
            runs.succeed(conn, run_id)
        _step(steps, name, state, detail, t0)
    return failed


def _paper_step(deps: Deps, as_of: date, steps: list[dict]) -> bool:
    """Run every strategy with paper on up to D's open (quantlab/live/paper.py). One run record per try (job_runs: product = paper:<id>);
    T already stored = skipped without a record (the schedule calls every 30 minutes). Returns "whether anything failed"; one strategy failing does not affect the others."""
    if deps.paper_strategies is None or deps.paper_step is None:
        return False
    t0 = time.monotonic()
    if deps.paper_close_off is not None:
        try:
            ended = deps.paper_close_off()
            if ended:
                _step(steps, "paper:off", "done", f"paper switched off, account ended: {', '.join(ended)}", t0)
        except Exception as e:  # noqa: BLE001 -- the running ones still go ahead
            _step(steps, "paper:off", "failed", f"{type(e).__name__}: {e}", t0)
    try:
        todo = deps.paper_strategies()
        store = deps.open_store()
    except Exception as e:  # noqa: BLE001
        _step(steps, "paper", "failed", f"{type(e).__name__}: {e}", t0)
        return True
    s = deps.settings
    failed = False
    for strategy in todo:
        t0 = time.monotonic()
        name = f"paper:{strategy.id}"
        try:
            if deps.paper_has_day is not None and deps.paper_has_day(strategy, as_of):
                _step(steps, name, "skipped", f"{strategy.id}: the day before {as_of} is stored already", t0)
                continue
        except Exception as e:  # noqa: BLE001 -- cannot tell (bucket unreachable): run; paper.step checks again
            log("jobs.daily.paper_has_day_failed", severity="WARNING", strategy=strategy.id, error=f"{type(e).__name__}: {e}")
        with deps.connect() as conn:
            run_id, _ = runs.start(conn, name, as_of, NO_MODEL, "primary", code_version=s.code_version, data_version=store.version)
        try:
            state, detail = deps.paper_step(store, strategy, as_of)
        except Exception as e:  # noqa: BLE001
            _finish(deps, run_id, "model_error" if type(e).__name__ == "PaperError" else "internal", e)
            _step(steps, name, "failed", f"{type(e).__name__}: {e}", t0)
            failed = True
            continue
        with deps.connect() as conn:
            runs.succeed(conn, run_id)
        _step(steps, name, state, detail, t0)
    return failed


def _features_step(deps: Deps, as_of: date, steps: list[dict]) -> bool:
    t0 = time.monotonic()
    store = deps.open_store()
    if deps.has_features(store, as_of):
        _step(steps, "features", "skipped", f"features already have {as_of}", t0)
        return True
    s = deps.settings
    with deps.connect() as conn:
        run_id, attempt = runs.start(conn, "features", as_of, NO_MODEL, "primary", code_version=s.code_version,
                                     data_version=store.version)
    log("jobs.daily.features.start", as_of=as_of, attempt=attempt, base=store.version)
    try:
        version = deps.build_features(store, as_of)
    except Exception as e:  # noqa: BLE001
        _finish(deps, run_id, "internal", e)
        _step(steps, "features", "failed", f"{type(e).__name__}: {e}", t0)
        return False
    with deps.connect() as conn:
        runs.note(conn, run_id, data_version=version)
        runs.succeed(conn, run_id)
    _step(steps, "features", "done", f"version {version}", t0)
    return True


# -- small helpers --

def _close_abandoned(deps) -> None:
    """Records left running by a run that died (instance stopped, request cut off). We hold the lock, so none is really running."""
    with deps.connect() as conn:
        closed = runs.close_abandoned(conn)
    for r in closed:
        log("jobs.daily.abandoned", severity="WARNING", product=r["product"], as_of=r["as_of"], run_id=str(r["run_id"]),
            started_at=r["started_at"])


def _failed_before(deps, day, kind) -> bool:
    """Whether the data update for this day has failed with this kind before (not counting the one just recorded)."""
    with deps.connect() as conn:
        n = conn.execute("select count(*) as n from job_runs where product = 'data' and as_of = %s and error_kind = %s",
                         (day, kind)).fetchone()["n"]
    return n > 1

def _step(steps, name, state, detail, t0, **extra):
    row = {"name": name, "state": state, "detail": detail, "seconds": round(time.monotonic() - t0, 1), **extra}
    steps.append(row)
    log("jobs.daily.step", severity="ERROR" if state == "failed" else "INFO", **row)


def _finish(deps, run_id, kind, error):
    with deps.connect() as conn:
        runs.finish(conn, run_id, "failed", kind, f"{type(error).__name__}: {error}")


def _save(deps, fn, *args):
    """Write the check results and issues to review. If it cannot be written (e.g. the table does not exist yet) only one log line is written; the pipeline is not affected."""
    try:
        with deps.connect() as conn:
            fn(conn, *args)
    except Exception as e:  # noqa: BLE001
        log("jobs.daily.record_failed", severity="WARNING", what=getattr(fn, "__name__", str(fn)),
            error=f"{type(e).__name__}: {e}")


def _failed_checks(checks) -> str:
    bad = [c for c in checks if getattr(c, "level", "") == "block" and not getattr(c, "ok", True)]
    return "; ".join(f"{c.name} ({c.detail})" for c in bad) or "(no specific check)"


def _results_error_kind(e: Exception) -> str:
    """model_error = the strategy ran but produced nothing for the day (outputs.OutputError: algorithm failed, or no insights);
    internal = anything else. Both kinds are already allowed by job_runs_error_kind_check (sql/005)."""
    return "model_error" if type(e).__name__ == "OutputError" else "internal"


def _error_kind(e: Exception) -> str:
    """FMP client errors are recorded as fmp_error, anything else as internal. Decided by class name (the fake FMP in tests is recognised too)."""
    return "fmp_error" if any(k.__name__.startswith("Fmp") for k in type(e).__mro__) else "internal"
