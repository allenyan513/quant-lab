"""ql backtest keeps a run on this laptop (sharing backtests was removed on 2026-12-07): nothing is recorded in the database
or uploaded, and ql admin backtest list / show read this laptop's run.json files."""
import json
import shutil
from datetime import date

import pytest

from quantlab.cli import main
from quantlab.engine.registry import STRATEGIES
from quantlab.research import experiments as E


def _long_12m(tmp_path):
    """A copy of strategies/long_12m with its window cut to the fake data's weeks: the dates live only in the code (2026-11-30)."""
    d = tmp_path / "long_12m"
    shutil.copytree(STRATEGIES / "long_12m", d)
    main_py = d / "main.py"
    code = main_py.read_text(encoding="utf-8")
    assert code.count("self.set_start_date(2008, 1, 1)") == 1
    main_py.write_text(code.replace("self.set_start_date(2008, 1, 1)",
                                    "self.set_start_date(2024, 11, 1)\n        self.set_end_date(2024, 12, 2)"), encoding="utf-8")
    return str(d)


def test_a_run_stays_on_the_laptop(fresh_store, pg, connect, tmp_path, monkeypatch, capsys):
    """A database and a data origin are configured, yet nothing is recorded or uploaded, and the output ends with the local report."""
    origin = tmp_path / "origin"
    shutil.copytree(fresh_store.root, origin)
    monkeypatch.setenv("QUANTLAB_DATA", str(fresh_store.root))
    monkeypatch.setenv("QUANTLAB_DATA_ORIGIN", str(origin))
    monkeypatch.setenv("QUANTLAB_DATABASE_URL", pg)
    assert main(["backtest", _long_12m(tmp_path)]) == 0
    with connect() as conn:
        assert E.find(conn, kind="backtest") == []
    [run] = list((fresh_store.root / "runs").iterdir())
    assert (run / "report.html").is_file() and not (origin / "runs").exists()
    out = capsys.readouterr().out
    assert "Dashboard" not in out and "uploaded" not in out and "  Report  " in out and out.endswith("(open it in a browser: no server needed)\n")


def test_start_and_end_are_gone(capsys):
    """The window lives in the code only; the old flags stop with where to change it instead of running another window."""
    assert main(["backtest", "long_12m", "--start", "2015-01-01"]) == 2
    out = capsys.readouterr().out
    assert "--start and --end are gone" in out and "set_start_date" in out


@pytest.mark.laptop                                                         # lightgbm is a dev dependency
def test_ablation_registers_as_a_study(fresh_store, pg, connect, monkeypatch):
    """Ablation linked to the database registration: before, kind = ablation was not accepted by the database constraint and failed right at the start. Now it is registered as research and the console's research page shows it."""
    import dataclasses

    import pytest

    pytest.importorskip("lightgbm")
    from quantlab.core.settings import Settings
    from quantlab.research import lab
    from quantlab.research.lab import presets as PR
    monkeypatch.setitem(PR.PRESETS, "test_fast", dataclasses.replace(
        PR.get("binary_v1"), name="test_fast", rounds=20, seeds=(0,), checkpoints=(10, 20), features=("roic", "earnings_yield"),
        first_test_year=2021, trees={**PR.TREES, "min_data_in_leaf": 50, "num_threads": 2}))

    @lab.column("_cap_twice")
    def cap(portal, on, sids):
        return portal.market_cap(sids)["market_cap"].reindex(sids)

    s = Settings(data_root=fresh_store.root, database_url=pg, code_version="test")
    r = lab.ablate(["_cap_twice"], horizon=3, preset="test_fast", store=fresh_store, settings=s, curve=False, cache=False)
    with connect() as conn:
        [row] = E.find(conn, kind="study", name="lab_ablate")
    assert row["run_id"] == r.run_id and row["status"] == "completed" and row["summary"]


def test_on_day_is_called_every_day(fresh_store, settings):
    """run_and_record calls the caller's hook (ql backtest's progress bar) after each trading day, the last one included."""
    from dataclasses import replace

    from quantlab.engine import backtest as B

    seen = []
    result, code = B.run_and_record(replace(settings, data_root=fresh_store.root), "long_12m", store=fresh_store,
                                    start=date(2024, 11, 1), end=date(2024, 11, 29),
                                    on_day=lambda done, total, day: seen.append((done, total, day)))
    assert code == 0 and seen[-1][0] == seen[-1][1] == len(seen) and seen[-1][2] == date(2024, 11, 29)
    assert (fresh_store.root / "runs" / result.run_id / "report.html").is_file()


def _run_json(root, run_id, name, status="completed", **extra):
    d = root / "runs" / run_id
    d.mkdir(parents=True)
    run = {"run_id": run_id, "kind": "backtest", "name": name, "params": {"top": "30"}, "start": "2024-11-01", "end": "2024-12-02",
           "code_version": "abc1234", "data_version": "v1", "where": "local", "status": status,
           "started_at": f"2026-12-0{run_id[-1]}T10:00:00Z", "statistics": {"Annual Return": "12.50%", "Sharpe Ratio": "0.91"}, **extra}
    (d / "run.json").write_text(json.dumps(run), encoding="utf-8")


def test_backtest_list_and_show(tmp_path, monkeypatch, capsys):
    """ql admin backtest list and show read this laptop's run.json files."""
    monkeypatch.setenv("QUANTLAB_DATA", str(tmp_path))
    _run_json(tmp_path, "20261201T100000-aaaaa1", "momentum_top20")
    _run_json(tmp_path, "20261202T100000-bbbbb2", "short_14", status="failed", error="ZeroDivisionError: division by zero")
    (tmp_path / "runs" / "20261203T100000-ccccc3").mkdir()                       # a study's folder without run.json: skipped
    assert main(["admin", "backtest", "list"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("Backtests on this laptop, newest first\n")
    assert out.index("20261202T100000-bbbbb2") < out.index("20261201T100000-aaaaa1")            # newest first
    assert main(["admin", "backtest", "list", "momentum_top20"]) == 0
    out = capsys.readouterr().out
    assert "20261201T100000-aaaaa1  momentum_top20" in out and "short_14" not in out and "12.50%" in out
    assert main(["admin", "backtest", "show", "20261202T100000-bbbbb2"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("✗ Backtest short_14 failed  20261202T100000-bbbbb2\n")
    assert "Window      2024-11-01 .. 2024-12-02" in out and "Parameters  top=30" in out and "ZeroDivisionError" in out
    assert "Folder" in out and "Dashboard" not in out
    assert main(["admin", "backtest", "show", "20261130T000000-zzzzzz"]) == 1

