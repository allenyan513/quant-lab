"""Strategies (quantlab/engine/registry.py): a strategy is a folder; ql new generates one that runs as is; ql backtest runs it."""

import json
import shutil

import pytest

from quantlab.cli import main
from quantlab.core.errors import QuantLabError
from quantlab.engine import registry
from quantlab.research import experiments as E

REAL = registry.STRATEGIES


@pytest.fixture
def strategies_dir(tmp_path, monkeypatch):
    d = tmp_path / "strategies"
    d.mkdir()
    monkeypatch.setattr(registry, "STRATEGIES", d)
    from quantlab.engine import api, templates
    shutil.copytree(REAL / templates.DEFAULT, d / templates.DEFAULT, ignore=shutil.ignore_patterns("__pycache__"))   # what ql new copies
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
    assert [s for s in registry.all_strategies() if s["name"] != "stock_bonds_7030"] == [
        {"name": "bare", "description": "", "owner": None, "owner_email": None, "outputs": False, "config_error": None},
        {"name": "news_one", "description": "uses news", "owner": "member_a", "owner_email": None, "outputs": False, "config_error": None},
        {"name": "old_one", "description": "", "owner": "member_c", "owner_email": None, "outputs": False,
         "config_error": 'strategies/old_one/config.json: "title" was dropped on 2026-12-01: the folder name is the name'}]
    assert registry.info("no_code") is None and registry.info("../news_one") is None
    for bad in ("News", "1abc", "a-b", ""):
        with pytest.raises(QuantLabError, match="is not allowed"):
            registry.check_name(bad)


def test_code_fingerprint_follows_the_code_not_the_labels(strategies_dir):
    """#332 item 65: a comment, docstring, note or the folder's laptop clutter keeps the fingerprint; any code, data file or
    parameter changes it. Past (repeated): #246, #306, #315, where a comment flagged every old backtest "Other code"."""
    d = strategies_dir / "algo"
    d.mkdir()
    (d / "main.py").write_text('"""Buys the top 20."""\nx = 1\n\n\ndef f(a):\n    """Doc."""\n    return a + x\n')
    (d / "config.json").write_text('{"description": "A", "parameters": {"top": "20"}}')
    first = registry.code_fingerprint(d)
    assert first.startswith(f"{registry.FORMAT}-")

    def keeps(write):
        write()
        assert registry.code_fingerprint(d) == first

    def changes(write, undo):
        write()
        assert registry.code_fingerprint(d) != first
        undo()
        assert registry.code_fingerprint(d) == first

    main_py = (d / "main.py").read_text()
    keeps(lambda: (d / "config.json").write_text('{"description": "B", "author": "me", "parameters": {"top": "20"}}'))
    keeps(lambda: (d / "main.py").write_text('"""Buys the best 20."""\nx = 1   # one\n\ndef f(a):\n    """Other."""\n'
                                             '    # add\n    return a + x\n'))
    keeps(lambda: (d / "README.md").write_text("notes"))
    keeps(lambda: (d / "research.ipynb").write_text('{"cells": []}'))           # a research notebook is not the strategy's code
    keeps(lambda: (d / ".DS_Store").write_bytes(b"\0"))
    keeps(lambda: ((d / "__pycache__").mkdir(), (d / "__pycache__" / "main.cpython-312.pyc").write_bytes(b"\1")))
    restore = lambda: (d / "main.py").write_text(main_py)                         # noqa: E731
    changes(lambda: (d / "main.py").write_text(main_py.replace("a + x", "a - x")), restore)
    changes(lambda: (d / "config.json").write_text('{"parameters": {"top": "30"}}'),
            lambda: (d / "config.json").write_text('{"parameters": {"top": "20"}}'))
    changes(lambda: (d / "signals.py").write_text("y = 2\n"), lambda: (d / "signals.py").unlink())
    changes(lambda: (d / "weights.csv").write_text("sid,w\n1,0.5\n"), lambda: (d / "weights.csv").unlink())   # a data file it reads
    assert registry.code_fingerprint(strategies_dir / "missing") is None


def test_old_fingerprints_are_not_compared():
    """Fingerprints recorded before 2026-12-03 (12 hex, another recipe) can't be compared: unknown, not "differs" (Allen 2026-12-03)."""
    now = registry.engine_fingerprint()
    assert registry.same(now, now) is True
    assert registry.same(f"{registry.FORMAT}-000000000000", now) is False
    assert registry.same("5ca1ab1e0000", now) is None and registry.same(None, now) is None


def test_ql_new_ends_with_the_folder(strategies_dir, capsys):
    assert main(["new", "news_one"]) == 0
    last = capsys.readouterr().out.splitlines()[-1]
    assert last.startswith("  Folder  ") and last.endswith("strategies/news_one/")     # where it is: last, no website link


@pytest.mark.slow
def test_a_new_strategy_backtests_as_it_is(fresh_store, strategies_dir, monkeypatch, capsys):
    """ql new, then ql backtest, with nothing in between (the live demo). RSP plays the bonds and the window is shorter: the fake
    data has no IEF and starts in 2019."""
    monkeypatch.setenv("QUANTLAB_DATA", str(fresh_store.root))
    monkeypatch.setenv("QUANTLAB_CODE_VERSION", "test123")
    assert main(["new", "demo"]) == 0
    main_py = strategies_dir / "demo" / "main.py"
    main_py.write_text(main_py.read_text().replace("set_start_date(2008, 1, 2)", "set_start_date(2023, 1, 3)"))
    assert main(["backtest", "demo", "--param", "bonds=RSP"]) == 0, capsys.readouterr()
    [run] = E.local_runs(fresh_store.root, name="demo", kind="backtest")
    assert run["status"] == "completed" and int(run["statistics"]["Fills"]) > 2                # bought, then rebalanced
    capsys.readouterr()
    assert main(["backtest", "demo"]) == 1 and "No price for IEF" in capsys.readouterr().out    # no data for it: says so


@pytest.mark.slow
@pytest.mark.laptop                                                           # ql research needs nbclient, ipykernel, scikit-learn
def test_the_ml_template_runs(fresh_store, strategies_dir, monkeypatch, capsys):
    """The ml template end to end: ql new --template ml, then ql research trains and saves the model, then ql backtest loads it and trades."""
    monkeypatch.setenv("QUANTLAB_DATA", str(fresh_store.root))
    monkeypatch.setenv("QUANTLAB_CODE_VERSION", "test123")
    assert main(["new", "rsi_volume", "--template", "ml", "--description", "buy oversold on a volume spike"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("✓ Created strategy rsi_volume  from ml\n") and "uv run ql research rsi_volume" in out
    assert out.splitlines()[-1].startswith("  Folder  ") and out.rstrip().endswith("strategies/rsi_volume/")   # where it is: last
    d = strategies_dir / "rsi_volume"
    assert {p.name for p in d.iterdir()} == {"main.py", "research.ipynb", "README.md", "config.json"}
    nb = json.loads((d / "research.ipynb").read_text(encoding="utf-8"))
    code = "".join("".join(c["source"]) + "\n" for c in nb["cells"] if c["cell_type"] == "code")
    assert nb["nbformat"] == 4 and "qb = QuantBook()" in code
    compile(code, "research.ipynb", "exec")                                   # the notebook's code is valid Python
    assert "class RsiVolume(QCAlgorithm)" in (d / "main.py").read_text(encoding="utf-8")
    assert registry.info("rsi_volume") == {"name": "rsi_volume", "description": "buy oversold on a volume spike",
                                           "owner": "member_b", "owner_email": "b@example.com", "outputs": False, "config_error": None}
    assert main(["new", "rsi_volume"]) == 2                                   # the folder already exists
    assert main(["backtest", "rsi_volume", "--run-dir", str(fresh_store.root / "no_model")]) == 1   # no model.pkl yet: says so
    assert "ql research rsi_volume" in capsys.readouterr().out
    # research trains and saves the model into the strategy's object store; the backtest loads it from there
    assert main(["research", "rsi_volume"]) == 0, capsys.readouterr()
    assert (fresh_store.root / "objects" / "rsi_volume" / "model.pkl").is_file()
    assert main(["backtest", "rsi_volume"]) == 0
    [run] = E.local_runs(fresh_store.root, name="rsi_volume", kind="backtest")              # kept on this laptop only
    assert run["status"] == "completed" and "Sharpe Ratio" in run["statistics"]


def test_engine_fingerprint_covers_every_file_that_decides_results(monkeypatch, tmp_path):
    """#332 item 65, #325 item 6: a change in loop.py, framework.py or clock.py changed results without the "engine changed" flag.
    Now every engine file but the ones that only record or present a run counts, a new one too; comments don't."""
    import shutil

    from quantlab.engine import registry as R
    fake = tmp_path / "engine"
    shutil.copytree(R.ENGINE, fake, ignore=shutil.ignore_patterns("__pycache__"))
    monkeypatch.setattr(R, "ENGINE", fake)
    same = R.engine_fingerprint()
    for f in ("loop.py", "framework.py", "clock.py", "brokerage.py", "statistics.py", "algorithm.py", "fields.csv"):
        assert (fake / f).is_file() and f not in R.NOT_RESULTS
        text = (fake / f).read_text()
        (fake / f).write_text(text + ("\nEXTRA = 1\n" if f.endswith(".py") else "x,y\n"))
        assert R.engine_fingerprint() != same, f
        if f.endswith(".py"):
            (fake / f).write_text(text + "\n# a comment\n")
            assert R.engine_fingerprint() == same, f"{f}: a comment changed the engine fingerprint"
        (fake / f).write_text(text)
    (fake / "registry.py").write_text((fake / "registry.py").read_text() + "\nEXTRA = 1\n")    # records runs: not results
    assert R.engine_fingerprint() == same
    (fake / "margin.py").write_text("RATE = 0.5\n")                                          # a new file counts by default
    assert R.engine_fingerprint() != same
