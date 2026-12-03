"""The structure returned by every GET endpoint matches the samples in tests/web/shapes/ (same keys, same value types).
The frontend types (web/src/api/types.ts) are checked against the same samples by web/src/api/shapes.check.ts.

If you change an endpoint's return value: rewrite the samples with `UPDATE_SHAPES=1 uv run pytest tests/web/test_shapes.py`, then run `pnpm typecheck`
to see whether the frontend types need to change too. Lists in the samples keep only the first two elements.
"""
import json
import os
from pathlib import Path

import pytest

SHAPES = Path(__file__).parent / "shapes"
# the value is a "name -> value" mapping (keys vary with the data): compare only the value types, not the keys
# summary: the main numbers of an experiment registration; research, evaluation and backtest statistics each have their own keys (the backtest of a strategy registered on 2026-11-26 is {"statistics": ...})
MAPS = {"counts", "params", "checks", "statistics", "charts", "detail", "series", "security", "by_version", "summary"}


def endpoints(w):
    bt = "20250101T120000-000000"                     # the first one of make_runs (a finished one)
    study = _study_id(w)
    return {
        "overview": "/api/overview",
        "runs": "/api/runs?limit=5",
        "pipeline": "/api/pipeline",
        "run": f"/api/runs/{_run_id(w)}",
        "backtests": "/api/backtests",
        "backtest": f"/api/backtests/{bt}",
        "evaluation": f"/api/backtests/{bt}/evaluation",
        "log": f"/api/backtests/{bt}/log?tail=3",
        "charts": f"/api/backtests/{bt}/charts",
        "backtest_insights": f"/api/backtests/{bt}/insights/{_insight_day(w, bt)}",
        "features": "/api/features",
        "studies": "/api/studies",
        "study": f"/api/studies/{study}",
        "data_tables": "/api/data/tables",
        "data_versions": "/api/data/versions",
        "data_checks": "/api/data/checks",
        "data_blocked": "/api/data/blocked",
        "data_quarantine": "/api/data/quarantine",
        "data_suspects": "/api/data/suspects?kind=cap",
        "data_window": "/api/data/window?kind=cap&sid=5&day=2022-06-01",
        "data_reviews": "/api/data/reviews",
        "data_issues": "/api/data/issues",
        "security": "/api/data/securities/SPY",
        "lab_me": "/api/lab/me",
        "lab_users": "/api/lab/users",
        "team_strategies": "/api/team/strategies",
        "team_strategy": "/api/team/strategies/news_test",
        "team_curves": "/api/team/strategies/news_test/curves?ids=20250201T120000-news00",
        "result_index": "/api/team/strategies/long_12m/results",
        "result_file": f"/api/team/strategies/long_12m/results/{w.last_day}",
        "paper": "/api/team/strategies/paper_demo/paper",
        "paper_day": "/api/team/strategies/paper_demo/paper/a1/2024-12-02",
        "paper_orders": "/api/team/strategies/paper_demo/paper/a1/orders?limit=3",
        "paper_log": "/api/team/strategies/paper_demo/paper/a1/log?tail=3",
    }


def _run_id(w):
    with w.connect() as conn:
        return str(conn.execute("select run_id from job_runs where product = 'long_12m' limit 1").fetchone()["run_id"])


def _night_calls(w):
    """A few calls on the night /api/pipeline shows by default, so its sample has a call of each kind."""
    import json
    import uuid
    from datetime import datetime, time, timedelta

    from quantlab.api.internal.pipeline import default_night
    from quantlab.core import NY
    night = default_night(datetime.combine(w.last_day, time(12), NY))
    step = {"name": "data", "state": "done", "detail": "version v1", "seconds": 1.0}
    with w.connect() as conn:
        if conn.execute("select 1 from task_calls limit 1").fetchone():
            return
        for task, source, hh, state, detail in (("daily", "scheduler", 17, "done", {"steps": [step]}),
                                                ("daily", "manual", 23, "failed", {"steps": [step], "error": "x"}),
                                                ("watchdog", "scheduler", 21.5, "ok", {"problems": ["x"]})):
            t = datetime.combine(night, time(int(hh), int(hh % 1 * 60)), NY)
            conn.execute("insert into task_calls (call_id, task, source, called_at, as_of, state, http_status, finished_at, detail) "
                         "values (%s, %s, %s, %s, %s, %s, 200, %s, %s::jsonb)",
                         (uuid.uuid4(), task, source, t, night, state, t + timedelta(seconds=1), json.dumps(detail)))


def _study_id(w):
    with w.connect() as conn:
        return conn.execute("select run_id from experiments where kind = 'study' limit 1").fetchone()["run_id"]


def _insight_day(w, bt):
    return sorted((w.root / "runs" / bt / "insights").glob("*.json"))[-1].stem


def trim(v):
    if isinstance(v, dict):
        return {k: trim(x) for k, x in v.items()}
    if isinstance(v, list):
        return [trim(x) for x in v[:2]]
    return v


def kind(v):
    if v is None:
        return None
    if isinstance(v, bool):
        return "bool"
    if isinstance(v, int | float):
        return "number"
    return type(v).__name__


def same_shape(sample, actual, path="$"):
    """sample and actual have the same structure: dicts have the same keys (except those in MAPS) and values have the same types; None matches anything."""
    if sample is None or actual is None:
        return
    assert kind(sample) == kind(actual), f"{path}: the sample is {kind(sample)}, the response is {kind(actual)}"
    if isinstance(sample, dict):
        if path.rsplit(".", 1)[-1] not in MAPS:
            assert set(sample) == set(actual), f"{path}: the keys differ, extra {set(actual) - set(sample)}, missing {set(sample) - set(actual)}"
        for k in set(sample) & set(actual):
            same_shape(sample[k], actual[k], f"{path}.{k}")
    elif isinstance(sample, list) and sample and actual:
        for i, x in enumerate(actual[:5]):           # pairs such as [date, value]: compare by position
            same_shape(sample[min(i, len(sample) - 1)], x, f"{path}[{i}]")


def test_shapes(world):
    client = world.client()
    with world.connect() as conn:                     # one account, so the users sample has a row (sign-in itself is tested in test_identity.py)
        conn.execute("insert into lab_members (user_id, email, name, role, last_seen_at) values ('shape-1', 'ann@x.com', 'Ann', 'member', now()) "
                     "on conflict (user_id) do nothing")
    _night_calls(world)
    update = os.environ.get("UPDATE_SHAPES") == "1"
    SHAPES.mkdir(exist_ok=True)
    for name, path in endpoints(world).items():
        r = client.get(path)
        assert r.status_code == 200, f"{path}: {r.status_code} {r.text[:300]}"
        body = r.json()
        f = SHAPES / f"{name}.json"
        if update:
            f.write_text(json.dumps(trim(body), ensure_ascii=False, indent=1) + "\n")
            continue
        if not f.exists():
            pytest.fail(f"no sample {f.name}: run once with UPDATE_SHAPES=1 to generate it")
        same_shape(json.loads(f.read_text()), body, name)


def test_every_sample_is_used(world):
    names = set(endpoints(world))
    assert {f.stem for f in SHAPES.glob("*.json")} <= names
