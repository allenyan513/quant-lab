"""Command-line output (quantlab/core/console.py): aligned blocks, plain text off a terminal, colour on one."""
import io

from quantlab.core import console


class Tty(io.StringIO):
    def isatty(self):
        return True


def test_blocks_are_aligned_and_plain_off_a_terminal():
    out = io.StringIO()
    console.status(True, "Created strategy x", '"X"', out=out)
    console.fields([("Folder", "strategies/x/"), ("Author", None), ("Dashboard", "http://h/x", "(note)")], out=out)
    console.fields([("Sharpe Ratio", "1.2"), ("Total Return", "-3.26%")], right=True, out=out)
    console.steps([("Write in", "main.py"), ("Run a backtest:", "uv run ql backtest x")], out=out)
    assert out.getvalue() == (
        '✓ Created strategy x  "X"\n'
        "\n"
        "  Folder     strategies/x/\n"             # Author has no value: skipped
        "  Dashboard  http://h/x\n"
        "             (note)\n"
        "\n"
        "  Sharpe Ratio     1.2\n"
        "  Total Return  -3.26%\n"
        "\n"
        "Next\n"
        "  1. Write in         main.py\n"
        "  2. Run a backtest:  uv run ql backtest x\n")


def test_colour_only_on_a_terminal():
    out = Tty()
    console.status(False, "Backtest failed", out=out)
    assert out.getvalue() == "\033[31m✗\033[0m \033[1mBacktest failed\033[0m\n"


def test_progress_bar_redraws_in_place_and_clears(monkeypatch):
    clock = iter([0.0, 10.0, 20.0])                                       # started, then one call per draw
    monkeypatch.setattr(console.time, "monotonic", lambda: next(clock))
    out = Tty()
    bar = console.Progress("Backtest", out=out, every=0)
    bar(1, 4, "2015-01-02")
    bar(4, 4, "2015-01-07")
    bar.clear()
    dim = lambda t: f"\033[2m{t}\033[0m"                                  # noqa: E731
    assert out.getvalue() == (
        f"\r\033[K  Backtest  █████░░░░░░░░░░░░░░░  1/4  2015-01-02  {dim('10s, ~30s left')}"
        f"\r\033[K  Backtest  ████████████████████  4/4  2015-01-07  {dim('20s, ~0s left')}"
        "\r\033[K")


def test_progress_bar_is_silent_off_a_terminal():
    out = io.StringIO()
    bar = console.Progress("Backtest", out=out, every=0)
    bar(1, 2, "2015-01-02")
    bar.clear()
    assert out.getvalue() == ""


def test_no_time_left_before_two_percent(monkeypatch):
    clock = iter([0.0, 1.0])
    monkeypatch.setattr(console.time, "monotonic", lambda: next(clock))
    out = Tty()
    console.Progress("Backtest", out=out, every=0)(1, 1000)
    assert out.getvalue().endswith("1/1000  \033[2m1s\033[0m")


def test_durations():
    assert [console._duration(x) for x in (0.4, 59, 80, 3599, 3720)] == ["0s", "59s", "1m 20s", "59m 59s", "1h 02m"]


def test_table_cuts_the_last_column_to_the_terminal(monkeypatch):
    monkeypatch.setenv("COLUMNS", "40")
    out = io.StringIO()
    console.table([("NAME", "<"), ("SHARPE", ">"), ("DESCRIPTION", "<")],
                  [["long_12m", "1.49", "Long term: ranking of the stocks most likely to beat SPY"], ["x", "-", "short"]], out=out)
    lines = out.getvalue().splitlines()
    assert lines == ["NAME      SHARPE  DESCRIPTION",
                     "long_12m    1.49  Long term: ranking o…",
                     "x              -  short"]
    assert all(len(line) < 40 for line in lines)
