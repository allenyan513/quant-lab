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
