"""CLI: ql versions (strategy versions: release, list), ql grades (grade a day by hand, status, compare two
publications).

    ql versions list [--product grades]
    ql versions score [--product grades]     version scores: compute and store every answer that is known but not yet
                                             computed (for a one-off catch-up; the pipeline does it normally)
    ql versions release v6 --from 2026-12-01 [--history-from 2025-12-01 | --no-history] [--by allen] [--note "..."]
        release = switch to this version from a given day (if not registered, it is registered automatically from the
        module in quantlab/models/). Before switching, its history is backfilled (a year by default, published as
        HISTORY_ROLE: the website stores it but doesn't show it), so the one-year chart on the website's stock page
        doesn't break. No switch if the history backfill has failures or conflicts.

    ql grades run --date 2026-11-24 [--product grades] [--models v4,v5] [--test] [--force] [--dry-run]
    ql grades backfill --from 2025-11-24 --to 2026-11-23 [--product grades]   backfill a range (each day's current
                                                                               version)
    ql grades status [--date ...] [--product grades]
    ql grades compare v2@2026-11-19 v4-test@2026-11-19

These commands connect to QCLAB_DATABASE_URL and **do not migrate the database** (a local .env may point at
production): migrations run at service start-up.
ql grades run is the only place in the grades layer that touches the data store, and only here: it reads that day of
the features table through DataPortal; grade_day and run_model themselves never touch the data store.
"""
import getpass
import json
import os
import sys
from contextlib import contextmanager
from datetime import date

from . import PRODUCTS


def _date(text):
    return date.fromisoformat(text) if text else None


def _dump(obj):
    print(json.dumps(obj, default=str, ensure_ascii=False, indent=1))


def register(subparsers) -> None:
    vs = subparsers.add_parser("versions", help="strategy versions: release, list").add_subparsers(dest="versions_command",
                                                                                     required=True)
    rel = vs.add_parser("release", help="switch to this version from a given day (backfills a year of history first)")
    rel.add_argument("model_version")
    rel.add_argument("--from", dest="first", required=True, type=date.fromisoformat, help="the first grading day on which it is the current version")
    rel.add_argument("--history-from", dest="history_from", type=date.fromisoformat, default=None,
                     help="where the history backfill starts (default: one year before --from)")
    rel.add_argument("--no-history", action="store_true", help="skip the history backfill (first version of a new strategy, or history already exists)")
    rel.add_argument("--by", default=None, help="who released it (default: $USER)")
    rel.add_argument("--note", default="")
    rel.add_argument("--product", choices=PRODUCTS, default=None, help="required when the version is neither registered nor has a model file")
    rel.add_argument("--schema", type=int, default=None)
    rel.add_argument("--universe", default=None)
    rel.add_argument("--description", default=None)
    rel.set_defaults(func=_release, model_file=None)
    ls = vs.add_parser("list", help="list versions and releases")
    ls.add_argument("--product", choices=PRODUCTS, default=None)
    ls.set_defaults(func=_list)
    sc = vs.add_parser("score", help="version scores: compute every revealed answer and save it to the DB (reads the local data directory)")
    sc.add_argument("--product", choices=PRODUCTS, default=None)
    sc.set_defaults(func=_score)

    g = subparsers.add_parser("grades", help="grades: run a day by hand, status, compare").add_subparsers(dest="grades_command",
                                                                                          required=True)
    r = g.add_parser("run", help="grade one day by hand (reads that day's features table)")
    r.add_argument("--date", required=True, type=date.fromisoformat)
    r.add_argument("--product", choices=PRODUCTS, default="grades")
    r.add_argument("--models", default=None, help="comma-separated; default: the current version on that day (other versions need --test)")
    r.add_argument("--test", action="store_true", help="record the role as test and suffix the version with -test; not served to the website")
    r.add_argument("--force", action="store_true", help="run again even if already published (the result can only be duplicate or conflict)")
    r.add_argument("--dry-run", action="store_true", help="build the grades, run the checks and print bucket counts without touching the DB")
    r.add_argument("--grid", choices=("D", "M"), default="D", help="which features grid to read (default: daily)")
    r.set_defaults(func=_run)
    b = g.add_parser("backfill", help="backfill: publish grades for a past range (current version of each day; published days are kept)")
    b.add_argument("--from", dest="first", required=True, type=date.fromisoformat)
    b.add_argument("--to", dest="last", required=True, type=date.fromisoformat)
    b.add_argument("--product", choices=PRODUCTS, default="grades")
    b.set_defaults(func=_backfill, models=None)
    st = g.add_parser("status", help="run status of the current version on a day")
    st.add_argument("--date", type=date.fromisoformat, default=None, help="default: the day due for grading (calendar.grading_day)")
    st.add_argument("--product", choices=PRODUCTS, default="grades")
    st.set_defaults(func=_status)
    c = g.add_parser("compare", help="compare two releases: version@date")
    c.add_argument("a")
    c.add_argument("b")
    c.add_argument("--json", action="store_true", help="print JSON instead of a text report")
    c.set_defaults(func=_compare)


def _connect(settings):
    from quantlab.core import db
    return db.connect(settings.db_url())


def _list(a, settings) -> int:
    from . import admin
    with _connect(settings) as conn:
        _dump(admin.describe(conn, a.product))
    return 0


def _score(a, settings) -> int:
    from quantlab.data.store import Store
    from quantlab.sweetvaluelab import scores as live
    with _connect(settings) as conn:
        n = live.precompute(conn, Store(settings.data_root), [a.product] if a.product else None)
    print(f"version scores: computed {n} new rows")
    return 0


def _release(a, settings) -> int:
    """Register (if not registered) -> backfill history -> switch to the current version. Stops before switching if
    the history backfill has failures or conflicts."""
    from datetime import timedelta
    from functools import partial

    from quantlab.core import db

    from . import admin, store
    connect = partial(db.connect, settings.db_url())
    try:
        with connect() as conn:
            m = store.model(conn, a.model_version)
            if m is None:
                info = _model_info(a)
                admin.add_model(conn, a.model_version, info["product"], info["schema"], info["universe"],
                                info["description"], info["model_file"])
                print(f"registered {a.model_version} ({info['product']})")
            product = (m or store.model(conn, a.model_version))["product"]
        if not a.no_history:
            first = a.history_from or a.first - timedelta(days=365)
            if not _history(a, settings, connect, product, first):
                return 1
        by = a.by or os.environ.get("USER") or getpass.getuser()
        with connect() as conn:
            admin.release(conn, a.model_version, a.first, by, a.note)
            _dump(admin.describe(conn, product))
    except admin.AdminError as e:
        print(f"versions: {e}", file=sys.stderr)
        return 2
    print(f"{product} is {a.model_version} from {a.first}")
    return 0


def _history(a, settings, connect, product, first) -> bool:
    """Backfill a.model_version's history over [first, the grading day before --from]. Returns whether the switch can
    go ahead."""
    from collections import Counter

    from quantlab.data import calendar as cal
    from quantlab.data.store import Store

    from . import job
    store = Store(settings.data_root)
    days = _days(store, first, cal.prev_session(a.first))
    print(f"backfilling {a.model_version} history: {days[0] if days else first} to {days[-1] if days else '—'}, "
          f"{len(days)} grading days; data version {store.version}")
    if not days:
        return True
    with publishing(settings, connect):
        done = job.backfill(connect, store, product, days, [a.model_version], code_version=settings.code_version,
                            execution=settings.execution, on_day=_show, history=True)
    counts = Counter(s.state for _, s in done)
    print("total: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    if counts.get("failed") or counts.get("conflict"):
        print("the history backfill had failures or conflicts; version not switched. Find out why and run again "
              "(published days are skipped)", file=sys.stderr)
        return False
    return True


def _days(store, first, last):
    """Grading days between first and last that the data reaches."""
    from quantlab.data import calendar as cal
    from quantlab.data.portal import DataPortal
    last_data = DataPortal(store).at(None).visible_through
    return [d for d in cal.sessions_between(first, last) if d <= cal.next_session(last_data)]


def _show(day, steps):
    print(f"  {day}  " + ("  ".join(f"{s.model_version}({s.role}) {s.state}{' ' + s.detail if s.state == 'failed' else ''}"
                                     for s in steps) or "no current version this day, skipped"), flush=True)


def _model_info(a) -> dict:
    """The fields needed to register a version: from the command line if given, else from the model file
    (quantlab.models.get)."""
    from .job import get_model
    module = None
    try:
        module = get_model(a.model_version)
    except (KeyError, ModuleNotFoundError):
        pass
    info = {"product": a.product or getattr(module, "PRODUCT", None),
            "schema": a.schema or getattr(module, "SCHEMA", None),
            "universe": a.universe or getattr(module, "UNIVERSE", None),
            "description": a.description or getattr(module, "DESCRIPTION", None),
            "model_file": a.model_file or (module.__name__.rsplit(".", 1)[-1] if module else None)}
    missing = [k for k in ("product", "schema", "universe", "description") if not info[k]]
    if missing:
        from .admin import AdminError
        raise AdminError(f"no model file for {a.model_version}; fill in by hand: {', '.join('--' + k for k in missing)}")
    return info


def load_features(settings, as_of: date, grid: str = "D"):
    """The feature table for as_of from the data store (all rows, including those outside the universe), and the date
    its data runs through. Read through DataPortal: the view at 00:00 on as_of, which sees data up to the close of
    D-1."""
    import pandas as pd

    from quantlab.data.portal import DataPortal
    from quantlab.data.store import Store
    store = Store(settings.data_root)
    features = DataPortal(store, as_of=as_of).features(on=as_of, grid=grid, only_universe=False)
    if features.empty:
        raise SystemExit(f"{as_of} is not in the feature table (grid={grid}): run ql features build first")
    data_through = pd.Timestamp(features["known_date"].max()).date()
    return features, data_through, store.version


def _run(a, settings) -> int:
    from functools import partial

    from quantlab.core import db

    from . import job
    from .daily import grade_day, validate
    features, data_through, data_version = load_features(settings, a.date, a.grid)
    wanted = [m.strip() for m in (a.models or "").split(",") if m.strip()] or None
    if a.dry_run:
        versions = wanted or [v for v in _all_versions(a.product)]
        out = []
        for v in versions:
            body = grade_day(features, job.get_model(v), a.date, data_through, role="test" if a.test else None)
            out.append({"model_version": v, "as_of": body["as_of"], "data_through": body["data_through"],
                        "universe": body["universe"], "counts": body["counts"], "problems": validate(body)})
        _dump(out)
        return 0
    connect = partial(db.connect, settings.db_url())
    with publishing(settings, connect, test=a.test):
        with connect() as conn:
            specs = job.plan(conn, a.product, a.date, wanted, a.test)
        if not specs:
            print(f"nothing to run on {a.date} ({a.product} has no current version this day; or use --models and "
                  "--test)", file=sys.stderr)
            return 1
        steps = [job.run_model(connect, a.product, s, a.date, features, data_through, code_version=settings.code_version,
                               data_version=data_version, execution=settings.execution, force=a.force) for s in specs]
    _dump([s.__dict__ for s in steps])
    return job.exit_code(steps)


@contextmanager
def publishing(settings, connect, test: bool = False):
    """Two gates before publishing real grades by hand (ql grades run, ql grades backfill):
    - code with uncommitted changes (code version ending in -dirty) does not publish real grades: once published it
      can't be taken back, and it must be clear which code computed it. The test role is exempt.
    - take the daily pipeline's lock: when publishing alongside the scheduled run, sequence numbers may come out in the
      opposite order to commits, and the website, pulling by sequence number, would miss one.
      If the lock can't be taken (the pipeline is running), exit with an error."""
    from quantlab.core.db import advisory_lock
    from quantlab.jobs.daily import PIPELINE_LOCK
    if not test and settings.code_version.endswith("-dirty"):
        raise SystemExit(f"the code has uncommitted changes ({settings.code_version}); can't publish real grades. "
                         "Commit first, or use --test")
    with connect() as conn, advisory_lock(conn, PIPELINE_LOCK) as got:
        if not got:
            raise SystemExit("the daily pipeline (or another publishing job) is running; couldn't take the lock. Try again when it finishes")
        yield


def _backfill(a, settings) -> int:
    from collections import Counter
    from functools import partial

    from quantlab.core import db
    from quantlab.data.store import Store

    from . import job
    store = Store(settings.data_root)
    days = _days(store, a.first, a.last)
    if not days:
        print(f"no grading days that can be computed between {a.first} and {a.last}", file=sys.stderr)
        return 1
    print(f"backfilling {a.product}: {days[0]} to {days[-1]}, {len(days)} grading days; data version {store.version}")
    connect = partial(db.connect, settings.db_url())
    with publishing(settings, connect):
        done = job.backfill(connect, store, a.product, days, code_version=settings.code_version,
                            execution=settings.execution, on_day=_show)
    counts = Counter(s.state for _, s in done)
    print("total: " + ", ".join(f"{k} {v}" for k, v in sorted(counts.items())))
    return 1 if counts.get("failed") or counts.get("conflict") else 0


def _all_versions(product):
    import importlib
    return importlib.import_module("quantlab.models").all_versions(product)


def _status(a, settings) -> int:
    from quantlab.core import runs
    from quantlab.data import calendar

    from . import store
    day = a.date or calendar.grading_day()
    out = {"as_of": day, "product": a.product, "models": []}
    with _connect(settings) as conn:
        for m in [m for m in store.on_day(conn, a.product, day) if m["role"] == "primary"]:
            done = runs.published(conn, a.product, day, m["model_version"])
            last = runs.last_run(conn, a.product, day, m["model_version"])
            out["models"].append({"model_version": m["model_version"], "role": m["role"],
                                  "published_seq": done["published_seq"] if done else None,
                                  "last_status": last and last["status"], "error_kind": last and last["error_kind"],
                                  "error": last and last["error"]})
    _dump(out)
    return 0


def _compare(a, settings) -> int:
    from . import compare
    with _connect(settings) as conn:
        report = compare.compare(conn, compare.parse_key(a.a), compare.parse_key(a.b))
    if a.json:
        _dump({**report, "crosstab": [{"a": ga, "b": gb, "n": n} for (ga, gb), n in report["crosstab"].items()]})
    else:
        print(compare.render(report), end="")
    return 0
