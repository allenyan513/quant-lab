"""After ql backtest: registered in the database (the console's backtest page reads it), and the run directory uploaded to the canonical copy (the console's detail page reads it)."""
import shutil
from datetime import date

from quantlab.cli import main
from quantlab.research import experiments as E


def test_backtest_is_registered_and_uploaded(fresh_store, pg, connect, tmp_path, monkeypatch, capsys):
    origin = tmp_path / "origin"
    shutil.copytree(fresh_store.root, origin)
    monkeypatch.setenv("QUANTLAB_DATA", str(fresh_store.root))
    monkeypatch.setenv("QUANTLAB_DATA_ORIGIN", str(origin))
    monkeypatch.setenv("QCLAB_DATABASE_URL", pg)
    monkeypatch.setenv("QUANTLAB_CODE_VERSION", "test123")
    assert main(["backtest", "long_12m", "--start", "2024-11-01", "--end", "2024-12-02"]) == 0
    with connect() as conn:
        [row] = E.find(conn, kind="backtest")
    assert row["name"] == "long_12m" and row["status"] == "completed" and row["code_version"] == "test123"
    assert row["params"]["start"] == "2024-11-01" and row["data_version"] == fresh_store.version
    assert (fresh_store.root / "runs" / row["run_id"] / "run.json").exists()
    assert (origin / "runs" / row["run_id"] / "run.json").exists()
    out = capsys.readouterr().out
    assert out.startswith(f"✓ Backtest completed  {row['run_id']}\n")
    assert out.endswith(f"  Dashboard  http://localhost:5173/dashboard/strategy/long_12m/backtests/{row['run_id']}\n"
                        "             (needs ./scripts/dev.sh running)\n")                       # where the run is: last


def test_no_dashboard_link_when_the_run_is_not_registered(fresh_store, pg, tmp_path, monkeypatch, capsys):
    """Only a registered run is on the site: no link with --run-dir, nor without a database."""
    monkeypatch.setenv("QUANTLAB_DATA", str(fresh_store.root))
    monkeypatch.setenv("QCLAB_DATABASE_URL", pg)
    args = ["backtest", "long_12m", "--start", "2024-11-01", "--end", "2024-12-02"]
    assert main([*args, "--run-dir", str(tmp_path / "own")]) == 0
    monkeypatch.delenv("QCLAB_DATABASE_URL")
    assert main(args) == 0
    out = capsys.readouterr().out
    assert out.count("Backtest completed") == 2 and "Dashboard" not in out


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


def test_progress_is_written_while_it_runs(fresh_store, pg, connect, monkeypatch):
    """run_and_record writes how far the run has got (last write on the last day) and who asked for it."""
    from quantlab.core.settings import Settings
    from quantlab.engine import backtest as B

    monkeypatch.setattr(B, "PROGRESS_EVERY", 0.0)
    s = Settings(data_root=fresh_store.root, database_url=pg, code_version="test")
    seen = []                                                                      # the caller's own hook (ql backtest's bar) runs too
    result, code = B.run_and_record(s, "long_12m", store=fresh_store, start=date(2024, 11, 1),
                                    end=date(2024, 11, 29), where="cloud", requested_by="a@x.com",
                                    on_day=lambda done, total, day: seen.append((done, total, day)))
    assert code == 0 and seen[-1][0] == seen[-1][1] == len(seen) and seen[-1][2] == date(2024, 11, 29)
    with connect() as conn:
        row = E.get(conn, result.run_id)
    assert row["status"] == "completed" and row["place"] == "cloud" and row["requested_by"] == "a@x.com"
    assert row["progress"]["done"] == row["progress"]["total"] > 0 and row["progress"]["day"] == "2024-11-29"
