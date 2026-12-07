"""Fake database records and daily results: for tests and local console development (quantlab/api/internal/dev.py and the tests).

    seed_database(conn, store, days)    run records of the daily pipeline (data, features, each live strategy's results step) for the
                                        last `days` days of the daily feature grid, two failed data updates, one failed results run,
                                        and the experiment registrations of make_runs. Does nothing if job_runs already has rows
    seed_results(settings, store, days) the real daily result files (outputs.produce) of every live strategy for the last `days`
                                        days of the daily feature grid (skipped where they exist), with fake_trained_models
    fake_trained_models(root)           context manager: the trained models (short_v1) read a tiny fake tree file under root
                                        instead of the real one (which only the bucket has), so the same fake data gives the
                                        same results on every machine

Writes the tables directly, without the pipeline. The data directory comes from quantlab/testing/fixtures.py.
"""
import json
import uuid
from contextlib import contextmanager
from dataclasses import replace
from datetime import date, datetime, time, timedelta

from quantlab.data.calendar import prev_session
from quantlab.data.store import Store
from quantlab.live import outputs

from .fixtures import make_runs


def grid_days(store: Store, days: int) -> list[date]:
    """The last `days` days of the daily grid of the fake features table, oldest first."""
    got = store.sql("select distinct date from features where grid = 'D' order by date")["date"]
    return [d.date() for d in got][-days:]


def _split(feature: int, threshold: float, low: float, high: float) -> dict:
    return {"tree_structure": {"split_feature": feature, "threshold": threshold, "decision_type": "<=", "default_left": True,
                               "missing_type": "NaN", "left_child": {"leaf_value": low}, "right_child": {"leaf_value": high}}}


@contextmanager
def fake_trained_models(root):
    """short_v1 scores with trees from <data dir>/models/short_v1/model.json.gz: the real file is in the bucket (and maybe on
    a laptop), never in fake data. Inside this block it reads a tiny file of the same format written to root instead
    (two trees: short-term return and ROIC, so scores differ between stocks), with MODEL_SHA256 set to that file's hash.
    Everything is put back on exit. Tests and local fake data must never depend on the real file."""
    from quantlab import models
    from quantlab.models import trained as _trained
    short_v1 = models.get("short_v1")
    f = short_v1.FEATURES
    dump = {"feature_names": list(f), "tree_info": [_split(f.index("ret_5d"), 0.0, -0.2, 0.3),
                                                    _split(f.index("roic"), 0.1, -0.1, 0.15)]}
    _, sha = _trained.save(root, short_v1.VERSION, _trained.pack(short_v1.VERSION, f, [dump], {"note": "fake, for tests"}))
    real_sha, real_load = short_v1.MODEL_SHA256, _trained.load

    def load(version, expect_sha256, root_=None):
        return _trained.read(_trained.path(root, version), expect_sha256)

    short_v1.MODEL_SHA256, _trained.load = sha, load
    try:
        yield sha
    finally:
        short_v1.MODEL_SHA256, _trained.load = real_sha, real_load


def seed_results(settings, store: Store, days: int = 2, strategies=None) -> list[tuple[str, date]]:
    """Write the result files of every live strategy for the last `days` grid days. Returns the (strategy, day) pairs written.
    Never uploads: the master (data_origin) is cleared, so fake results cannot reach the bucket whatever .env says.
    The trained models read the fake tree file (fake_trained_models, written under the store's root)."""
    settings = replace(settings, data_origin=None)
    out = []
    with fake_trained_models(store.root):
        for s in outputs.output_strategies() if strategies is None else strategies:
            for d in grid_days(store, days):
                state, _ = outputs.produce(settings, store, s, d, now=datetime(2025, 1, 1, 0, 0))
                if state == "done":
                    out.append((s.id, d))
    return out


def seed_database(conn, store: Store, days: int = 30, strategies=None) -> dict:
    """Fill an empty migrated database with pipeline run records and experiment registrations. Returns {"days": [...], "runs": n}.
    The results run records are "succeeded" on the days that have a result file and on no others, except one failed try
    (error_kind model_error) on the day before the first result file, so the console's board shows every state."""
    if conn.execute("select 1 from job_runs limit 1").fetchone():
        return {"days": [], "runs": 0}
    grid = grid_days(store, days)
    live = outputs.output_strategies() if strategies is None else strategies
    n = 0
    for d in grid:
        for product, day in (("data", prev_session(d)), ("features", d)):
            _run(conn, product, day, "-", "succeeded", store.version)
            n += 1
        for s in live:
            if outputs.exists(store.root, s.id, d):
                _run(conn, s.id, d, s.version or "-", "succeeded", store.version)
                n += 1
    for s in live:
        written = [d for d in grid if outputs.exists(store.root, s.id, d)]
        before = [d for d in grid if written and d < written[0]]
        if before:
            _run(conn, s.id, before[-1], s.version or "-", "failed", store.version, "model_error",
                 f"OutputError: {s.id} {before[-1]} emitted no insights (fake)")
            n += 1
    for d, kind, message in ((grid[-min(3, len(grid))], "data_not_ready", "fake data: FMP has no close for the day yet"),
                             (grid[-min(8, len(grid))], "internal", "fake data: RuntimeError('a simulated failure')")):
        _run(conn, "data", d, "-", "failed", None, kind, message)
        n += 1
    if conn.execute("select to_regclass('experiments') as t").fetchone()["t"]:
        for run_id in make_runs(store):
            run = json.loads((store.root / "runs" / run_id / "run.json").read_text())
            ev = store.root / "runs" / run_id / "evaluation.json"
            summary = json.loads(ev.read_text())["summary"] if ev.exists() else None
            conn.execute(
                "insert into experiments (run_id, kind, name, params, code_version, data_version, place, status, "
                "summary, error, started_at, finished_at) values (%s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)",
                (run_id, run["kind"], run["name"], json.dumps(run["params"]), run["code_version"], run["data_version"],
                 run["where"], run["status"], json.dumps(summary) if summary else None, run["error"],
                 run["started_at"], run["finished_at"]))
    return {"days": grid, "runs": n}


def _run(conn, product, as_of, model_version, status, data_version, error_kind=None, error=None):
    attempt = conn.execute("select count(*) + 1 as n from job_runs where product = %s and as_of = %s and model_version = %s",
                           (product, as_of, model_version)).fetchone()["n"]
    started = datetime.combine(as_of - timedelta(days=1), time(23, 40))
    conn.execute("insert into job_runs (run_id, product, as_of, model_version, role, status, attempt, code_version, "
                 "data_version, started_at, finished_at, error_kind, error) "
                 "values (%s, %s, %s, %s, 'primary', %s, %s, 'fixture', %s, %s, %s, %s, %s)",
                 (uuid.uuid4(), product, as_of, model_version, status, attempt, data_version, started,
                  started + timedelta(seconds=40), error_kind, error))


def strategy_folders(root, extra: list[dict]):
    """A strategies/ folder for tests and the fake-data server (2026-11-29: sites list folders): a copy of the repo's strategies plus `extra`,
    each {name, author, author_email, description}, with a main.py that only needs to exist. Returns the folder."""
    import shutil
    from pathlib import Path

    from quantlab.core.settings import REPO
    root = Path(root)
    if root.exists():
        shutil.rmtree(root)
    shutil.copytree(REPO / "strategies", root, ignore=shutil.ignore_patterns("__pycache__"))
    for s in extra:
        d = root / s["name"]
        d.mkdir()
        (d / "main.py").write_text(f"# {s['name']}: a fake strategy\n", encoding="utf-8")
        (d / "config.json").write_text(json.dumps({k: v for k, v in s.items() if k != "name"}, indent=2) + "\n", encoding="utf-8")
    return root
