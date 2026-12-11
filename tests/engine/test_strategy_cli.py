"""The user commands around a strategy (quantlab/cli/__init__.py, quantlab/cli/strategy.py): help by steps, "did you mean",
a re-prompt for a strategy name on a terminal, report.html, and ql research running a notebook."""
import json

import pytest

from quantlab import cli
from quantlab.cli import common as scli
from quantlab.engine import registry, report


@pytest.fixture
def strategies_dir(tmp_path, monkeypatch):
    d = tmp_path / "strategies"
    for name in ("momentum_top20", "short_7d"):
        (d / name).mkdir(parents=True)
        (d / name / "main.py").write_text("", encoding="utf-8")
    monkeypatch.setattr(registry, "STRATEGIES", d)
    return d


def test_ql_alone_prints_the_steps(capsys):
    assert cli.main([]) == 0
    out = capsys.readouterr().out
    for line in ("uv run ql doctor", "uv run ql new rsi_dip", "uv run ql research rsi_dip", "uv run ql backtest rsi_dip"):
        assert line in out


def test_unknown_command_suggests_the_nearest(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["backtst"])
    assert e.value.code == 2 and "did you mean backtest?" in capsys.readouterr().err


def test_version(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--version"])
    assert capsys.readouterr().out.startswith("QuantLab ")


def test_a_wrong_strategy_name_is_asked_again_on_a_terminal(strategies_dir, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    asked = iter(["nope", "momentum_top20"])
    assert scli.strategy_name("momentm", ask=lambda prompt: next(asked)) == "momentum_top20"
    err = capsys.readouterr().err
    assert "did you mean momentum_top20?" in err and "no strategy 'nope'" in err


def test_a_wrong_strategy_name_exits_off_a_terminal(strategies_dir, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    with pytest.raises(SystemExit) as e:
        scli.strategy_name("momentm")
    assert e.value.code == 2


def test_report_is_one_page_with_what_the_run_left(tmp_path):
    run = tmp_path / "run"
    (run / "charts").mkdir(parents=True)
    (run / "run.json").write_text(json.dumps({"name": "x<y", "status": "completed", "run_id": "r1", "start": "2024-01-02",
                                              "end": "2024-03-28", "statistics": {"Sharpe Ratio": "1.2", "Annual Return": "8%"}}))
    curve = {"series": {"Strategy": [["2024-01-02", 1.0], ["2024-03-28", 1.1]], "Benchmark": [["2024-01-02", 1.0], ["2024-03-28", 1.05]]}}
    (run / "charts" / "Equity.json").write_text(json.dumps(curve))
    (run / "trades.csv").write_text("day,symbol,quantity,price\n2024-01-03,AAA,10,5.5\n")
    page = report.write(run).read_text(encoding="utf-8")
    assert "x&lt;y" in page and "<svg" in page and "Sharpe Ratio" in page and "AAA" in page
    assert "<script src=" not in page and "http" not in page.split("</style>")[0]        # inline assets only: opens offline


def test_report_of_a_failed_run_shows_the_error(tmp_path):
    (tmp_path / "run.json").write_text(json.dumps({"status": "failed", "error": "No model.pkl yet"}))
    page = report.write(tmp_path).read_text(encoding="utf-8")
    assert "class=error" in page and "No model.pkl yet" in page


def notebook(path, *cells):
    nb = {"cells": [{"cell_type": "code", "metadata": {}, "source": c, "execution_count": None, "outputs": []} for c in cells],
          "metadata": {"kernelspec": {"name": "python3", "display_name": "Python 3", "language": "python"}},
          "nbformat": 4, "nbformat_minor": 5}
    path.write_text(json.dumps(nb), encoding="utf-8")


@pytest.mark.laptop                                                           # nbclient and ipykernel are dev dependencies
def test_a_notebook_runs_in_its_folder_and_keeps_its_outputs(tmp_path):
    from quantlab.research import notebook as run_nb
    nb = tmp_path / "research.ipynb"
    notebook(nb, "import os; print(os.path.basename(os.getcwd()))", "print(1 / 0)", "print('never')")
    ran = run_nb.run(nb)
    assert ran.cells == 2 and ran.total == 3 and ran.error == "cell 2: ZeroDivisionError: division by zero"
    assert ran.printed == [f"{tmp_path.name}\n"]                             # it ran in the notebook's own folder
    saved = json.loads(nb.read_text(encoding="utf-8"))
    assert "".join(saved["cells"][0]["outputs"][0]["text"]) == f"{tmp_path.name}\n"   # outputs written back, up to the failed cell
    assert saved["cells"][2]["outputs"] == []


def test_a_missing_notebook_is_a_clear_error(tmp_path):
    from quantlab.research import notebook as run_nb
    with pytest.raises(run_nb.NotebookError, match="does not exist"):
        run_nb.run(tmp_path / "nope.ipynb")
