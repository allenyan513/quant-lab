"""Strategy registry (quantlab/engine/registry.py): ql new registers in the database and generates a strategy folder that runs as is; ql backtest saves the statistics into the registration."""
from pathlib import Path

import pytest

from quantlab.cli import main
from quantlab.contracts.errors import QuantLabError
from quantlab.engine import registry
from quantlab.research import experiments as E


@pytest.fixture
def strategies_dir(tmp_path, monkeypatch):
    d = tmp_path / "strategies"
    d.mkdir()
    monkeypatch.setattr(registry, "STRATEGIES", d)
    from quantlab.engine import api
    monkeypatch.setattr(api, "STRATEGIES", d)               # ql backtest <name> also looks here
    monkeypatch.setattr(registry, "git_author", lambda cwd=None: ("member_b", "b@example.com"))
    return d


def test_register_rules(connect):
    with connect() as conn:
        row = registry.register(conn, "news_one", "News One", "uses news", "member_a", None)
        assert row["owner"] == "member_a" and row["created_at"]
        with pytest.raises(QuantLabError, match="already registered by member_a"):
            registry.register(conn, "news_one", "other", "", "member_b", None)
        for bad in ("News", "1abc", "a-b", ""):
            with pytest.raises(QuantLabError, match="is not allowed"):
                registry.register(conn, bad, "x", "", "member_b", None)
        with pytest.raises(QuantLabError, match="grades product"):
            registry.register(conn, "grades", "x", "", "member_b", None)
        with pytest.raises(QuantLabError, match="display name"):
            registry.register(conn, "news_two", "  ", "", "member_b", None)
        assert [r["name"] for r in registry.all_strategies(conn)] == ["news_one"]


def test_ql_new_registers_scaffolds_and_the_template_runs(fresh_store, pg, connect, strategies_dir, monkeypatch, capsys):
    monkeypatch.setenv("QUANTLAB_DATA", str(fresh_store.root))
    monkeypatch.setenv("QCLAB_DATABASE_URL", pg)
    monkeypatch.setenv("QUANTLAB_CODE_VERSION", "test123")
    assert main(["new", "rsi_volume", "RSI plus volume", "--description", "buy oversold on a volume spike"]) == 0
    out = capsys.readouterr().out
    assert "Registered:" in out and "ql backtest rsi_volume" in out
    d = strategies_dir / "rsi_volume"
    assert {p.name for p in d.iterdir()} == {"main.py", "README.md", "config.json"}
    assert "class RsiVolume(QCAlgorithm)" in (d / "main.py").read_text(encoding="utf-8")
    assert main(["new", "rsi_volume", "again"]) == 2                          # the folder already exists
    # the generated template runs as is, and the statistics of the finished run are saved into the registration
    assert main(["backtest", "rsi_volume", "--start", "2023-01-01", "--end", "2024-06-28"]) == 0
    with connect() as conn:
        [reg] = registry.all_strategies(conn)
        [run] = E.find(conn, kind="backtest", name="rsi_volume")
    assert reg["owner"] == "member_b" and reg["backtests"] == 1
    assert run["status"] == "completed" and "Sharpe Ratio" in run["summary"]["statistics"]
    assert run["summary"]["engine"] == registry.engine_fingerprint()                 # engine fingerprint
    with connect() as conn:
        [c] = registry.curves(conn, [run["run_id"]])                                 # the equity curve was uploaded automatically
    assert c["strategy"][0] > 0 and len(c["dates"]) == len(c["strategy"]) == len(c["benchmark"]) > 300


def test_register_only_needs_an_existing_folder(pg, connect, strategies_dir, monkeypatch):
    monkeypatch.setenv("QCLAB_DATABASE_URL", pg)
    assert main(["new", "old_algo", "old one", "--register-only"]) == 2               # no main.py
    (strategies_dir / "old_algo").mkdir()
    (strategies_dir / "old_algo" / "main.py").write_text("x = 1\n")
    assert main(["new", "old_algo", "old one", "--register-only"]) == 0
    with connect() as conn:
        assert registry.get(conn, "old_algo")["title"] == "old one"


def test_curve_is_thinned_but_keeps_the_last_day(tmp_path):
    import json
    days = [f"2020-01-{i:04d}" for i in range(4000)]
    (tmp_path / "charts").mkdir()
    (tmp_path / "charts" / "Equity.json").write_text(json.dumps({"series": {
        "Strategy": [[d, 1 + i / 1e4] for i, d in enumerate(days)], "Benchmark": [[d, 1.0] for d in days]}}))
    c = registry.curve_of(tmp_path)
    assert len(c["dates"]) == registry.MAX_POINTS and c["dates"][0] == days[0] and c["dates"][-1] == days[-1]
    assert c["strategy"][-1] == 1 + 3999 / 1e4 and set(c["benchmark"]) == {1.0}
    assert registry.curve_of(tmp_path / "missing") is None


def test_engine_fingerprint_changes_with_the_rules(monkeypatch, tmp_path):
    """If the fill rules file changes, the fingerprint changes (online this is used to flag "engine changed")."""
    import shutil

    from quantlab.engine import registry as R
    fake = tmp_path / "engine"
    fake.mkdir()
    for f in R.ENGINE_FILES:
        shutil.copy(Path(R.__file__).parent / f, fake / f)
    monkeypatch.setattr(R, "__file__", str(fake / "registry.py"))
    same = R.engine_fingerprint()
    (fake / "brokerage.py").write_text((fake / "brokerage.py").read_text() + "\nDEFAULT_SLIPPAGE = 0.0\n")
    assert same != R.engine_fingerprint()
