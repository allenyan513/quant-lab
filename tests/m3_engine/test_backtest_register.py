"""ql backtest 跑完：登记进库（后台的回测页读它）、运行目录传进正本（后台的详情页读它）。"""
import shutil

from quantlab.cli import main
from quantlab.research import experiments as E


def test_backtest_is_registered_and_uploaded(fresh_store, pg, connect, tmp_path, monkeypatch):
    origin = tmp_path / "origin"
    shutil.copytree(fresh_store.root, origin)
    monkeypatch.setenv("QUANTLAB_DATA", str(fresh_store.root))
    monkeypatch.setenv("QUANTLAB_DATA_ORIGIN", str(origin))
    monkeypatch.setenv("QCLAB_DATABASE_URL", pg)
    monkeypatch.setenv("QUANTLAB_CODE_VERSION", "test123")
    assert main(["backtest", "grades_long", "--start", "2024-11-01", "--end", "2024-12-02"]) == 0
    with connect() as conn:
        [row] = E.find(conn, kind="backtest")
    assert row["name"] == "grades_long" and row["status"] == "completed" and row["code_version"] == "test123"
    assert row["params"]["start"] == "2024-11-01" and row["data_version"] == fresh_store.version
    assert (fresh_store.root / "runs" / row["run_id"] / "run.json").exists()
    assert (origin / "runs" / row["run_id"] / "run.json").exists()


def test_ablation_registers_as_a_study(fresh_store, pg, connect, monkeypatch):
    """消融连着库登记：以前 kind = ablation，库的约束不认，一开头就失败。现在登记成研究，后台的研究页看得到。"""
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
