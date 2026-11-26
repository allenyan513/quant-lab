"""The daily pipeline.

    (1) update data (data.update; (2) the checks run inside it, before it commits) -> (3) build the feature table for rating day D -> daily results: each live strategy
    (live = true in strategies/*/config.json) runs for that day; the result goes to results/<strategy id>/<date>.json in the bucket (quantlab/outputs.py)
    -> (4)(5) each grade product's current version computes one day and publishes (plan and run_model of products.grades.job)

This module only decides "what order to call things in, what to do on failure, and what to record". What each step actually does is a function in
another module, injected through Deps: the real ones in steps.real_deps(settings), fakes in tests.

Why this is enough:
- Idempotent: each step first checks whether it is already done (data updated, D in the feature table, this version published) and skips if so.
  So the pipeline can be triggered as often as you like.
- Retry: there is no retry logic. The schedule fires every 30 minutes and each run only does the steps that have not succeeded yet.
- Mutual exclusion: one database lock. If it cannot be taken (the previous run is still going) exit at once with state busy.
- One strategy failing does not affect the others: run_model does not raise.
- Current version failed: the state of this run is failed and the next trigger retries. If it is still unpublished at the deadline, the watchdog (watchdog.py) alerts.
"""
import json
import time
from collections.abc import Callable, Sequence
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
from quantlab.sweetvaluelab.watchdog import PRODUCTS_WITH_PRIMARY

from . import alerts

PIPELINE_LOCK = 7_310_002            # one database lock: only one pipeline at a time (also the lock for writing the data warehouse; maintenance jobs use the same one)
NO_MODEL = "-"                       # model_version value in the run records of data update and feature build


@dataclass
class Deps:
    """Everything the pipeline uses. Real ones in steps.real_deps(settings); fakes in tests.

    connect          () -> context manager for a database connection (one transaction)
    open_store       () -> current version of the data directory (re-reads CURRENT on every call)
    updated_through  (store) -> the trading day the data is updated through
    update_data      (store, day) -> UpdateReport (data.update; may raise DataNotReady, DataCheckFailed)
    record_checks    (conn, day, checks, data_version) -> None (writes data_checks)
    record_issues    (conn, issues) -> int (writes data_issues)
    has_features     (store, as_of) -> whether the feature table has the day as_of (grid = D)
    build_features   (store, as_of) -> new data version (build_features + write_features of factors.api)
    load_features    (store, as_of) -> (that day of the feature table, row index sid; data_through)
    plan             (conn, product, as_of, models, test) -> [{"model_version", "role", ...}]
    run_model        (connect, product, spec, as_of, features, data_through, *, ...) -> Step
    on_day           (conn, product, as_of) -> current version for that day (admin.on_day; used by the deadline check)
    record_flags     (conn, store) -> {kind: row count} (quality.precompute_flags: precompute the suspicious values of the admin review page); None = skip
    record_companies (conn, store, as_of) -> how many were stored (grades.companies.precompute: company info next to the grade table); None = skip
    record_coverage  (conn, store, as_of) -> number of factors (factors.coverage.precompute: coverage on the factor library page); None = skip
    record_scores    (conn, store) -> row count (research.live.precompute: scores of versions whose answers were just revealed); None = skip
    live_strategies  () -> live strategies (outputs.live_strategies); None = no daily results
    produce          (store, strategy, as_of) -> (state, detail) (outputs.produce: run one day, write the result file)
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
    load_features: Callable[[Any, date], tuple[Any, date]]
    plan: Callable[..., list[dict]]
    run_model: Callable[..., Any]
    on_day: Callable[..., list[dict]]
    now: Callable[[], datetime] = field(default=lambda: datetime.now(NY))
    record_flags: Callable[..., dict] | None = None
    record_companies: Callable[..., int] | None = None
    record_coverage: Callable[..., int] | None = None
    record_scores: Callable[..., int] | None = None
    live_strategies: Callable[[], list] | None = None
    produce: Callable[..., tuple[str, str]] | None = None


@dataclass
class Outcome:
    as_of: date                      # rating day D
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


def run(deps: Deps, as_of: date | None = None, products: Sequence[str] = ("grades",),
        models: Sequence[str] | None = None, test: bool = False, force: bool = False) -> Outcome:
    """Run the pipeline once. as_of=None: rate the next trading day.
    as_of is a past day: backfill that day (the data step is skipped; features and grades are computed from the data known at that time)."""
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
        log("jobs.daily.start", as_of=as_of, data_day=data_day, products=list(products), test=test, force=force)

        # (1) update data (including (2) checks: update runs the checks itself before committing)
        state = _data_step(deps, data_day, steps)
        if state != "done":
            return done(state)
        _flags_step(deps, steps)

        # (3) features
        if not _features_step(deps, as_of, steps):
            return done("failed")
        _companies_step(deps, as_of, steps)
        _coverage_step(deps, as_of, steps)

        # daily results (the platform's output): every live strategy runs this day. On failure this run counts as failed and the next trigger retries; it does not block the grades below
        failed = False if test else _results_step(deps, as_of, steps)

        # (4)(5) grades and publishing; (6) version scores (last: failing to compute them must not delay publishing)
        failed = _grade_steps(deps, as_of, products, models, test, force, steps) or failed
        if not test:
            _scores_step(deps, steps)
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
                                     data_version=store.version, execution=s.execution)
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
                                             f"Data was not committed and grades will not be published. See .claude/rules/deploy.md")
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
    If it cannot be computed, only one log line is written: the page computes them itself and grading is not affected."""
    if deps.record_flags is None:
        return
    t0 = time.monotonic()
    try:
        store = deps.open_store()
        with deps.connect() as conn:
            got = deps.record_flags(conn, store)
    except Exception as e:  # noqa: BLE001
        log("jobs.daily.flags_failed", severity="WARNING", error=f"{type(e).__name__}: {e}")
        _step(steps, "suspects", "failed", f"{type(e).__name__}: {e} (grades not affected; the review page computes it on demand)", t0)
        return
    detail = ", ".join(f"{k} {n} rows" for k, n in got.items())
    _step(steps, "suspects", "done" if got else "skipped", f"suspect values for the review page computed: {detail}" if got else "already computed for this data", t0)


def _companies_step(deps: Deps, as_of: date, steps: list[dict]) -> None:
    """Precompute the company name, industry and market cap next to the grade table into the database (company_snapshots) so the admin grade-day page reads them directly.
    If it cannot be computed, only one log line is written: the admin computes them itself and grading is not affected."""
    if deps.record_companies is None:
        return
    t0 = time.monotonic()
    try:
        store = deps.open_store()
        with deps.connect() as conn:
            n = deps.record_companies(conn, store, as_of)
    except Exception as e:  # noqa: BLE001
        log("jobs.daily.companies_failed", severity="WARNING", error=f"{type(e).__name__}: {e}")
        _step(steps, "companies", "failed", f"{type(e).__name__}: {e} (grades not affected; the console computes it on demand)", t0)
        return
    _step(steps, "companies", "done" if n else "skipped", f"company info for the grades table computed: {n} stocks" if n else "already computed for this day", t0)


def _scores_step(deps: Deps, steps: list[dict]) -> None:
    """Compare the grades whose answers were just revealed with the real returns and store them in version_scores (scores on the admin version page). If it cannot be computed, only one log line is written: it is computed tomorrow."""
    if deps.record_scores is None:
        return
    t0 = time.monotonic()
    try:
        store = deps.open_store()
        with deps.connect() as conn:
            n = deps.record_scores(conn, store)
    except Exception as e:  # noqa: BLE001
        log("jobs.daily.scores_failed", severity="WARNING", error=f"{type(e).__name__}: {e}")
        _step(steps, "scores", "failed", f"{type(e).__name__}: {e} (grades not affected; continues tomorrow)", t0)
        return
    _step(steps, "scores", "done" if n else "skipped", f"version scores: {n} new rows" if n else "no newly revealed outcomes", t0)


def _coverage_step(deps: Deps, as_of: date, steps: list[dict]) -> None:
    """Precompute the coverage of the factor library page into the database (factor_coverage). If it cannot be computed, only one log line is written: the admin computes it itself and grading is not affected."""
    if deps.record_coverage is None:
        return
    t0 = time.monotonic()
    try:
        store = deps.open_store()
        with deps.connect() as conn:
            n = deps.record_coverage(conn, store, as_of)
    except Exception as e:  # noqa: BLE001
        log("jobs.daily.coverage_failed", severity="WARNING", error=f"{type(e).__name__}: {e}")
        _step(steps, "coverage", "failed", f"{type(e).__name__}: {e} (grades not affected; the console computes it on demand)", t0)
        return
    _step(steps, "coverage", "done" if n else "skipped", f"factor coverage computed: {n} factors" if n else "no features yet", t0)


def _results_step(deps: Deps, as_of: date, steps: list[dict]) -> bool:
    """Run every live strategy for this day and write the result files (skip if already there). Returns "whether anything failed"."""
    if deps.live_strategies is None or deps.produce is None:
        return False
    t0 = time.monotonic()
    try:
        todo = deps.live_strategies()
        store = deps.open_store()
    except Exception as e:  # noqa: BLE001
        _step(steps, "results", "failed", f"{type(e).__name__}: {e}", t0)
        return True
    failed = False
    for strategy in todo:
        t0 = time.monotonic()
        try:
            state, detail = deps.produce(store, strategy, as_of)
        except Exception as e:  # noqa: BLE001 -- one strategy failing does not affect the others
            state, detail = "failed", f"{type(e).__name__}: {e}"
            failed = True
        _step(steps, f"results:{strategy.id}", state, detail, t0)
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
                                     data_version=store.version, execution=s.execution)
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


def _grade_steps(deps, as_of, products, models, test, force, steps) -> bool:
    """Compute and publish one day for each strategy's current version (or the test one). Returns "whether anything failed"."""
    t0 = time.monotonic()
    try:
        store = deps.open_store()
        features, data_through = deps.load_features(store, as_of)
    except Exception as e:  # noqa: BLE001
        _step(steps, "features:load", "failed", f"{type(e).__name__}: {e}", t0)
        return True
    s = deps.settings
    failed_primary = False
    for product in products:
        t0 = time.monotonic()
        try:
            with deps.connect() as conn:
                todo = deps.plan(conn, product, as_of, models, test)
        except Exception as e:  # noqa: BLE001 -- e.g. a version in --models that is not registered
            _step(steps, f"{product}:plan", "failed", f"{type(e).__name__}: {e}", t0)
            failed_primary = True
            continue
        if not test and not any(spec["role"] == "primary" for spec in todo):
            if product in PRODUCTS_WITH_PRIMARY:
                _step(steps, f"{product}:plan", "failed", f"no current version for {as_of} (ql versions release)", t0)
                failed_primary = True
            elif not todo:                             # strategy not live yet: with no current version do nothing
                _step(steps, f"{product}:plan", "skipped", f"no version released yet for {as_of}", t0)
        for spec in todo:
            t0 = time.monotonic()
            step = deps.run_model(deps.connect, product, spec, as_of, features, data_through,
                                  code_version=s.code_version, data_version=store.version,
                                  execution=s.execution, force=force)
            _step(steps, f"{product}:{step.model_version}", step.state, step.detail, t0, role=step.role, seq=step.seq)
            if step.state == "conflict":
                alerts.fire("conflict", f"{product} {as_of} {step.model_version} ({step.role}): the rerun differs from what was published; "
                                        f"not published. Published results never change; find the cause and publish a new version if a correction is needed")
            if step.state in ("failed", "conflict"):
                failed_primary = True
    return failed_primary


# -- small helpers --

def _failed_before(deps, day, kind) -> bool:
    """Whether the data update for this day has failed with this kind before (not counting the one just recorded)."""
    with deps.connect() as conn:
        n = conn.execute("select count(*) as n from job_runs where product = 'data' and as_of = %s and error_kind = %s",
                         (day, kind)).fetchone()["n"]
    return n > 1

def _step(steps, name, state, detail, t0, **extra):
    row = {"name": name, "state": state, "detail": detail, "seconds": round(time.monotonic() - t0, 1), **extra}
    steps.append(row)
    log("jobs.daily.step", severity="ERROR" if state in ("failed", "conflict") else "INFO", **row)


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


def _error_kind(e: Exception) -> str:
    """FMP client errors are recorded as fmp_error, anything else as internal. Decided by class name (the fake FMP in tests is recognised too)."""
    return "fmp_error" if any(k.__name__.startswith("Fmp") for k in type(e).__mro__) else "internal"
