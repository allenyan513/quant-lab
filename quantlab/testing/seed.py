"""Fake database records and daily results: for tests and local console development (quantlab/api/internal/dev.py, ql admin fixtures seed).

    seed_database(conn, store, days)    run records of the daily pipeline (data, features, each live strategy's results step) for the
                                        last `days` days of the daily feature grid, two failed data updates, one failed results run,
                                        and the experiment registrations of make_runs. Does nothing if job_runs already has rows
    seed_results(settings, store, days) the real daily result files (outputs.produce) of every live strategy for the last `days`
                                        days of the daily feature grid (skipped where they exist), with fake_trained_models
    seed_paper(settings, store, root)   a paper account of strategies/paper_demo with two segments (quantlab/live/paper.py)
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


PAPER_DEMO = "paper_demo"
_PAPER_CODE = '''from AlgorithmImports import *


class PaperDemo(QCAlgorithm):
    """A fake strategy for the Paper trade tab: holds SPY, buys a little every morning, trims on Fridays."""

    def initialize(self):
        self.set_cash(100_000)
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(9, 0), self.morning)

    def morning(self):
        qty = int(self.get_parameter("qty", 5))
        if not self.portfolio[self.spy].invested:
            self.market_order(self.spy, 100, tag="start")
        elif self.time.weekday() == 4:
            self.market_order(self.spy, -qty, tag="trim")
        else:
            self.market_order(self.spy, qty, tag="add")
        self.log(f"morning {self.time.date()}: {self.portfolio[self.spy].quantity:g} SPY")
'''


@contextmanager
def _data_through(day: date):
    """Inside: the engine sees `day` as the last day of data, as on the night after that close (the fake data runs further)."""
    from quantlab.engine import context
    real = context.Context.data_last_day
    context.Context.data_last_day = property(lambda self: day)
    try:
        yield
    finally:
        context.Context.data_last_day = real


def seed_paper(settings, store: Store, strategies_root, connect=None) -> list[str]:
    """A paper account for the Paper trade tab (quantlab/live/paper.py): strategies/paper_demo with paper on, opened 2024-11-01, its
    parameters changed for the last night (a second segment from 2024-12-02), run every night to the fake data's end. Nothing is uploaded. With connect, one
    succeeded job_runs record (product paper:paper_demo) for the last night. Skipped when the account exists. Returns the steps' details."""
    from pathlib import Path

    from quantlab.core import runs
    from quantlab.data.calendar import next_session
    from quantlab.live import paper
    settings = replace(settings, data_origin=None)
    d = Path(strategies_root) / PAPER_DEMO
    d.mkdir(parents=True, exist_ok=True)
    (d / "main.py").write_text(_PAPER_CODE, encoding="utf-8")

    def config(qty):
        (d / "config.json").write_text(json.dumps({"author": "Member B", "description": "Fake: paper trading demo",
                                                   "parameters": {"qty": qty}, "paper_trade": {"enabled": True}}, indent=2) + "\n",
                                       encoding="utf-8")
    if paper.read_accounts(store.root, PAPER_DEMO) is not None:     # the folder is written again (sites rebuild strategies/), the account stays
        config(8)
        return []
    last = date.fromisoformat(store.info("calendar")["max_date"])
    out = []
    for qty, as_of in ((5, date(2024, 11, 1)), (5, date(2024, 12, 2)), (8, next_session(last))):
        config(qty)
        [s] = [s for s in paper.paper_strategies(Path(strategies_root)) if s.id == PAPER_DEMO]
        with _data_through(prev_session(as_of)):
            out.append(paper.step(settings, store, s, as_of, now=datetime(2025, 1, 1, 0, 0))[1])
    if connect is not None:
        with connect() as conn:
            run_id, _ = runs.start(conn, f"paper:{PAPER_DEMO}", next_session(last), "-", "primary", code_version="test",
                                   data_version=store.version)
            runs.succeed(conn, run_id)
    return out
