"""Strategies (quantlab/engine/registry.py): a strategy is a folder; ql new generates one that runs as is; ql backtest records the run with its fingerprints."""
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


def test_strategies_are_folders(strategies_dir):
    """A strategy = a folder with a main.py, named by its folder; author and description come from config.json, defaults when it
    has none; a refused config.json still lists the strategy, with the reason."""
    (strategies_dir / "news_one").mkdir()
    (strategies_dir / "news_one" / "main.py").write_text("x = 1\n")
    (strategies_dir / "news_one" / "config.json").write_text('{"author": "member_a", "description": "uses news"}')
    (strategies_dir / "old_one").mkdir()
    (strategies_dir / "old_one" / "main.py").write_text("x = 1\n")
    (strategies_dir / "old_one" / "config.json").write_text('{"title": "Old One", "author": "member_c"}')
    (strategies_dir / "bare").mkdir()
    (strategies_dir / "bare" / "main.py").write_text("x = 1\n")
    (strategies_dir / "no_code").mkdir()                                       # no main.py: not a strategy
    (strategies_dir / "Bad-Name").mkdir()
    (strategies_dir / "Bad-Name" / "main.py").write_text("x = 1\n")
    assert registry.all_strategies() == [
        {"name": "bare", "description": "", "owner": None, "owner_email": None, "outputs": False, "config_error": None},
        {"name": "news_one", "description": "uses news", "owner": "member_a", "owner_email": None, "outputs": False, "config_error": None},
        {"name": "old_one", "description": "", "owner": "member_c", "owner_email": None, "outputs": False,
         "config_error": 'strategies/old_one/config.json: "title" was dropped on 2026-12-01: the folder name is the name'}]
    assert registry.info("no_code") is None and registry.info("../news_one") is None
    for bad in ("News", "1abc", "a-b", ""):
        with pytest.raises(QuantLabError, match="is not allowed"):
            registry.check_name(bad)


def test_code_fingerprint_follows_the_code_not_the_labels(strategies_dir):
    d = strategies_dir / "algo"
    d.mkdir()
    (d / "main.py").write_text("x = 1\n")
    (d / "config.json").write_text('{"description": "A", "parameters": {"top": "20"}}')
    first = registry.code_fingerprint(d)
    (d / "config.json").write_text('{"description": "B", "author": "me", "parameters": {"top": "20"}}')
    assert registry.code_fingerprint(d) == first                                 # description and author are not code
    (d / "config.json").write_text('{"parameters": {"top": "30"}}')
    assert registry.code_fingerprint(d) != first                                 # parameters are
    (d / "config.json").write_text('{"parameters": {"top": "20"}}')
    (d / "signals.py").write_text("y = 2\n")
    assert registry.code_fingerprint(d) != first                                 # so is any .py
    assert registry.code_fingerprint(strategies_dir / "missing") is None


def test_ql_new_links_to_the_local_dashboard_it_is_told(strategies_dir, monkeypatch, capsys):
    monkeypatch.setenv("QUANTLAB_DASHBOARD_URL", "http://localhost:5174/dashboard/")       # dev.sh on another WEB_PORT
    assert main(["new", "news_one"]) == 0
    assert "Dashboard  http://localhost:5174/dashboard/strategy/news_one\n" in capsys.readouterr().out


@pytest.mark.slow
def test_ql_new_scaffolds_and_the_template_runs(fresh_store, pg, connect, strategies_dir, monkeypatch, capsys):
    monkeypatch.setenv("QUANTLAB_DATA", str(fresh_store.root))
    monkeypatch.setenv("QCLAB_DATABASE_URL", pg)
    monkeypatch.setenv("QUANTLAB_CODE_VERSION", "test123")
    assert main(["new", "rsi_volume", "--description", "buy oversold on a volume spike"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("✓ Created strategy rsi_volume\n") and "uv run ql backtest rsi_volume" in out
    assert out.endswith("  Dashboard  http://localhost:5173/dashboard/strategy/rsi_volume\n"   # the new strategy's page: last
                        "             (needs ./scripts/dev.sh running)\n")
    d = strategies_dir / "rsi_volume"
    assert {p.name for p in d.iterdir()} == {"main.py", "README.md", "config.json"}
    assert "class RsiVolume(QCAlgorithm)" in (d / "main.py").read_text(encoding="utf-8")
    assert registry.info("rsi_volume") == {"name": "rsi_volume", "description": "buy oversold on a volume spike",
                                           "owner": "member_b", "owner_email": "b@example.com", "outputs": False, "config_error": None}
    assert main(["new", "rsi_volume"]) == 2                                   # the folder already exists
    # the generated template runs as is; the run records who ran it, the statistics, the engine and the code fingerprints
    main_py = d / "main.py"                                                   # change the window in the code, as a teammate would
    main_py.write_text(main_py.read_text(encoding="utf-8").replace(
        "self.set_start_date(2015, 1, 1)", "self.set_start_date(2023, 1, 1)\n        self.set_end_date(2024, 6, 28)"), encoding="utf-8")
    assert main(["backtest", "rsi_volume"]) == 0
    with connect() as conn:
        [run] = E.find(conn, kind="backtest", name="rsi_volume")
    assert run["status"] == "completed" and "Sharpe Ratio" in run["summary"]["statistics"] and run["requested_by"] == "b@example.com"
    assert run["summary"]["engine"] == registry.engine_fingerprint()
    assert run["summary"]["code"] == registry.code_fingerprint(d)
    with connect() as conn:
        [c] = registry.curves(conn, [run["run_id"]])                                 # the equity curve was uploaded automatically
    assert c["strategy"][0] > 0 and len(c["dates"]) == len(c["strategy"]) == len(c["benchmark"]) > 300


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
