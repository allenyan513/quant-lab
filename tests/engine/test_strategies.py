"""The two live strategies long_12m and short_7d: backtest, single-day run, each day's insights (insights/<date>.json)."""
import csv
import json
from datetime import date

import pytest

from quantlab.data import calendar as cal


def check_insights(body: dict, as_of: str, version: str) -> list[dict]:
    """One day's insights: one per stock, "up" for those that got a score (magnitude is the score), "flat" for those that did not (tag is the reason). Returns the up ones."""
    assert body["as_of"] == as_of
    assert date.fromisoformat(body["data_through"]) == cal.prev_session(date.fromisoformat(as_of))
    rows = body["insights"]
    sids = [r["sid"] for r in rows]
    assert len(sids) == len(set(sids)) and all(isinstance(s, int) for s in sids)
    up = [r for r in rows if r["direction"] == "up"]
    assert up and all(r["magnitude"] is not None and r["tag"] is None for r in up)
    assert all(r["magnitude"] is None and r["tag"] for r in rows if r["direction"] == "flat")
    assert {r["direction"] for r in rows} <= {"up", "flat"}
    assert {r["source_model"] for r in rows} == {version}
    return up


def test_long_12m_backtest_and_live(runner, fake_models, tmp_path):
    r, out = runner.run("long_12m", date(2024, 10, 1), date(2025, 1, 2), params={"version": "t1"}, tag="l-bt")
    assert r.status == "completed", r.error
    days = ["2024-10-01", "2024-11-01", "2024-12-02", "2025-01-02"]
    assert sorted(p.stem for p in (out.run_dir / "insights").iterdir()) == days
    for d in days:
        check_insights(json.loads((out.run_dir / "insights" / f"{d}.json").read_text()), d, "t1")
    assert r.statistics["Insight Days"] == "4" and r.statistics["Last Day"] == "2025-01-02"
    # it trades (2026-11-29): the first scoring day's 20 best scores, bought at the next open; the insights above are unchanged
    with open(out.run_dir / "trades.csv", encoding="utf-8") as f:
        first = {t["symbol"] for t in csv.DictReader(f) if t["day"] == "2024-10-02"}
    up = check_insights(json.loads((out.run_dir / "insights" / "2024-10-01.json").read_text()), "2024-10-01", "t1")
    assert first == {r["symbol"] for r in sorted(up, key=lambda r: -r["magnitude"])[:20]}
    chart = json.loads((out.run_dir / "charts" / "Insight Count.json").read_text())
    assert [p[0] for p in chart["series"]["Scored"]] == days

    live, lout = runner.run("long_12m", date(2025, 1, 2), date(2025, 1, 2), params={"version": "t1"},
                            live_mode=True, tag="l-live")
    assert live.status == "completed", live.error
    a = json.loads((out.run_dir / "insights" / "2025-01-02.json").read_text())
    b = json.loads((lout.run_dir / "insights" / "2025-01-02.json").read_text())
    assert a == b                                     # the single-day run (daily grid) and the backtest (monthly grid) agree on the same day


def test_long_12m_scores_are_the_model(runner, fake_models, store):
    """magnitude is exactly the model's score (fake model t1 = roic)."""
    r, out = runner.run("long_12m", date(2024, 12, 2), date(2024, 12, 2), params={"version": "t1"}, tag="l-sc")
    assert r.status == "completed", r.error
    up = check_insights(json.loads((out.run_dir / "insights" / "2024-12-02.json").read_text()), "2024-12-02", "t1")
    f = store.read("features", where="date = ? and grid = 'M' and in_universe", params=[date(2024, 12, 2)])
    roic = dict(zip(f["sid"].astype(int), f["roic"], strict=True))
    assert {r["sid"]: r["magnitude"] for r in up} == {s: v for s, v in roic.items() if v == v}


def test_long_12m_missing_day_is_error_not_crash(runner, fake_models):
    r, out = runner.run("long_12m", date(2019, 6, 3), date(2019, 7, 1), params={"version": "t1"}, tag="l-none")
    assert r.status == "completed", r.error
    assert "the features table (grid=M) has no row for this day" in out.log()
    assert not (out.run_dir / "insights").exists()


def test_long_12m_daily_grid(runner, fake_models):
    r, out = runner.run("long_12m", date(2024, 12, 27), date(2024, 12, 31), params={"version": "t1", "grid": "D"},
                        tag="l-d")
    assert r.status == "completed", r.error
    assert sorted(p.stem for p in (out.run_dir / "insights").iterdir()) == ["2024-12-27", "2024-12-30", "2024-12-31"]


def test_short_7d_every_day(runner, fake_models):
    r, out = runner.run("short_7d", date(2024, 12, 27), date(2024, 12, 31), params={"version": "t1"}, tag="s-d")
    assert r.status == "completed", r.error
    days = ["2024-12-27", "2024-12-30", "2024-12-31"]
    assert sorted(p.stem for p in (out.run_dir / "insights").iterdir()) == days
    body = json.loads((out.run_dir / "insights" / "2024-12-30.json").read_text())
    up = check_insights(body, "2024-12-30", "t1")
    assert {r["period_days"] for r in up} == {10.0}


@pytest.mark.parametrize(("params", "version"), [({"version": "v4"}, "v4"), ({"version": "v5"}, "v5"), ({}, "v5")])
def test_long_12m_with_real_model(runner, params, version):
    """Run once with the real models v4 and v5. Without version, use the one in config.json (currently v5)."""
    models = pytest.importorskip("quantlab.models")
    try:
        models.get(version)
    except KeyError:
        pytest.skip(f"no {version}")
    r, out = runner.run("long_12m", date(2024, 11, 1), date(2024, 12, 2), params=params,
                        tag=f"l-{version}-{len(params)}")
    assert r.status == "completed", r.error
    check_insights(json.loads((out.run_dir / "insights" / "2024-12-02.json").read_text()), "2024-12-02", version)
