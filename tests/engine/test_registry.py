"""策略登记（quantlab/engine/registry.py）：ql new 登记进库、生成能直接跑的策略文件夹；ql backtest 把统计存进登记。"""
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
    monkeypatch.setattr(api, "STRATEGIES", d)               # ql backtest <名字> 也在这里找
    monkeypatch.setattr(registry, "git_author", lambda cwd=None: ("队员乙", "b@example.com"))
    return d


def test_register_rules(connect):
    with connect() as conn:
        row = registry.register(conn, "news_one", "新闻一号", "用新闻", "队员甲", None)
        assert row["owner"] == "队员甲" and row["created_at"]
        with pytest.raises(QuantLabError, match="已经被 队员甲 登记了"):
            registry.register(conn, "news_one", "别的", "", "队员乙", None)
        for bad in ("News", "1abc", "a-b", ""):
            with pytest.raises(QuantLabError, match="名字"):
                registry.register(conn, bad, "x", "", "队员乙", None)
        with pytest.raises(QuantLabError, match="评级产品"):
            registry.register(conn, "grades", "x", "", "队员乙", None)
        with pytest.raises(QuantLabError, match="显示名"):
            registry.register(conn, "news_two", "  ", "", "队员乙", None)
        assert [r["name"] for r in registry.all_strategies(conn)] == ["news_one"]


def test_ql_new_registers_scaffolds_and_the_template_runs(fresh_store, pg, connect, strategies_dir, monkeypatch, capsys):
    monkeypatch.setenv("QUANTLAB_DATA", str(fresh_store.root))
    monkeypatch.setenv("QCLAB_DATABASE_URL", pg)
    monkeypatch.setenv("QUANTLAB_CODE_VERSION", "test123")
    assert main(["new", "rsi_volume", "RSI 加成交量", "--description", "超卖又放量的买"]) == 0
    out = capsys.readouterr().out
    assert "登记好了" in out and "ql backtest rsi_volume" in out
    d = strategies_dir / "rsi_volume"
    assert {p.name for p in d.iterdir()} == {"main.py", "README.md", "config.json"}
    assert "class RsiVolume(QCAlgorithm)" in (d / "main.py").read_text(encoding="utf-8")
    assert main(["new", "rsi_volume", "再来一次"]) == 2                          # 文件夹已经有了
    # 生成的模板能直接跑，跑完的统计存进登记
    assert main(["backtest", "rsi_volume", "--start", "2023-01-01", "--end", "2024-06-28"]) == 0
    with connect() as conn:
        [reg] = registry.all_strategies(conn)
        [run] = E.find(conn, kind="backtest", name="rsi_volume")
    assert reg["owner"] == "队员乙" and reg["backtests"] == 1
    assert run["status"] == "completed" and "夏普" in run["summary"]["statistics"]


def test_register_only_needs_an_existing_folder(pg, connect, strategies_dir, monkeypatch):
    monkeypatch.setenv("QCLAB_DATABASE_URL", pg)
    assert main(["new", "old_algo", "旧的", "--register-only"]) == 2               # 没有 main.py
    (strategies_dir / "old_algo").mkdir()
    (strategies_dir / "old_algo" / "main.py").write_text("x = 1\n")
    assert main(["new", "old_algo", "旧的", "--register-only"]) == 0
    with connect() as conn:
        assert registry.get(conn, "old_algo")["title"] == "旧的"
