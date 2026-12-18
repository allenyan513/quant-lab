"""Profit by side, beta and alpha (quantlab/engine/brokerage.py "Profit by side", statistics.py, 2026-12-18). Fake data only.

| Case                                                                | Test                                             |
|---------------------------------------------------------------------|--------------------------------------------------|
| a short across a dividend: its fills, the dividend and the borrow fee | test_a_short_pays_its_dividend_and_fee_on_its_side |
| long to short in one fill: the closing shares and the fee split      | test_a_fill_across_zero_is_split_between_the_sides |
| the statistics add up; a long-only run has none, but beta and alpha  | test_the_sides_add_up_and_only_a_short_run_has_them |
| beta and alpha worked out from equity.csv                           | test_beta_and_alpha_by_hand                      |
| the report draws the sides                                          | test_the_report_draws_which_side_made_the_money   |
| a paper segment that inherits a short counts from its value then    | test_a_paper_segment_counts_from_what_it_inherited |
Every run here is also checked day by day by `reconcile` (tests/engine/ledger.py), written apart from the broker.
"""
import math
from datetime import date, timedelta

import numpy as np
import pandas as pd
import pytest
from ledger import CASH, benchmark, reconcile, rows, stat, strategy

from quantlab.data.portal import DataPortal
from quantlab.engine.api import run_algorithm
from quantlab.testing import cases as K


def _money(x: float) -> str:
    return f"${x:,.0f}"


def _trades(out) -> list[tuple[str, float, float, float]]:
    return [(t["day"], float(t["quantity"]), float(t["price"]), float(t["fee"])) for t in rows(out, "trades.csv")]


def test_a_short_pays_its_dividend_and_fee_on_its_side(runner, store):
    """Short 100 shares of the dividend payer a few days before an ex-date and cover after it. Flat at the end, so the short
    side's profit is the cash it moved: what the sale brought in less the cover and both fees, less the dividend it paid and
    the borrow fee. The long side made nothing."""
    sid = K.DIVIDEND_PAYER
    ex = DataPortal(store).table("dividends", ["ex_date", "amount"], "sid = ? and ex_date >= ?", [sid, date(2024, 3, 1)],
                                 order="ex_date").iloc[0]
    day = ex["ex_date"].date()
    r, out = runner(strategy(store, [(day - timedelta(days=7), sid, -100), (day + timedelta(days=7), sid, 100)], costs=True),
                    day - timedelta(days=10), day + timedelta(days=14))
    assert r.status == "completed", r.error
    got = reconcile(store, out)
    cash_moved = -sum(q * p + fee for _, q, p, fee in _trades(out))
    assert got["pnl"]["short"] == pytest.approx(cash_moved - 100 * float(ex["amount"]) - got["borrow"])
    assert got["pnl"]["long"] == 0 and got["borrow"] > 0
    last = rows(out, "equity.csv")[-1]
    assert float(last["short_pnl"]) == pytest.approx(got["pnl"]["short"]) and float(last["long_pnl"]) == 0
    assert stat(out, "Short P&L") == _money(got["pnl"]["short"]) and stat(out, "Long P&L") == "$0"


def test_a_fill_across_zero_is_split_between_the_sides(runner, store):
    """Buy 100, then sell 300 in one order (to short 200), then buy 200 back. The long side: 100 shares from the buy to the
    sale, its fee and a third of the sale's fee; the short side: 200 shares from the sale to the cover, two thirds of the
    sale's fee, the cover's fee and the borrow fee (SPY pays no dividend in these weeks)."""
    days = [date(2024, 4, 1), date(2024, 4, 8), date(2024, 4, 15)]
    r, out = runner(strategy(store, [(days[0], K.SPY, 100), (days[1], K.SPY, -300), (days[2], K.SPY, 200)], costs=True),
                    date(2024, 3, 28), date(2024, 4, 19))
    assert r.status == "completed", r.error
    (_, _, buy, f1), (_, _, sale, f2), (_, _, cover, f3) = _trades(out)
    got = reconcile(store, out)
    assert got["pnl"]["long"] == pytest.approx(100 * (sale - buy) - f1 - f2 / 3)
    assert got["pnl"]["short"] == pytest.approx(-200 * (cover - sale) - 2 * f2 / 3 - f3 - got["borrow"])


def test_the_sides_add_up_and_only_a_short_run_has_them(runner, store):
    """Long P&L + Short P&L + Interest P&L is the net profit (each rounded to a dollar). A long-only run writes no side
    columns and no side statistics, but has beta and alpha like every run with a benchmark."""
    q = math.trunc(50_000 / DataPortal(store).table("prices_daily", ["close"], "sid = ? and date = ?",
                                                    [K.SPY, date(2024, 3, 1)])["close"].iloc[0])
    r, out = runner(strategy(store, [(date(2024, 3, 4), K.SPY, -q), (date(2024, 3, 4), K.DIVIDEND_PAYER, 300)]),
                    date(2024, 3, 1), date(2024, 6, 28))
    assert r.status == "completed", r.error
    got = reconcile(store, out)
    end = float(rows(out, "equity.csv")[-1]["equity"])
    parts = [stat(out, k) for k in ("Long P&L", "Short P&L", "Interest P&L")]
    assert sum(float(p.replace("$", "").replace(",", "")) for p in parts) == pytest.approx(end - CASH, abs=2)
    assert got["pnl"]["long"] + got["pnl"]["short"] + got["earned"] - got["interest"] == pytest.approx(end - CASH)

    r, out = runner(strategy(store, [(date(2024, 3, 4), K.SPY, 100)], margin=False), date(2024, 3, 1), date(2024, 6, 28))
    assert "long_pnl" not in rows(out, "equity.csv")[0] and stat(out, "Long P&L") is None
    assert stat(out, "Beta") is not None and stat(out, "Alpha (Annual)") is not None


def test_beta_and_alpha_by_hand(runner, store):
    """Half the account in SPY, the benchmark: beta about 0.5. Worked out from equity.csv with numpy's least squares, over
    daily returns less the 1-month yield known the close before (tests/engine/ledger.py benchmark)."""
    q = math.trunc(50_000 / DataPortal(store).table("prices_daily", ["close"], "sid = ? and date = ?",
                                                    [K.SPY, date(2023, 12, 29)])["close"].iloc[0])
    r, out = runner(strategy(store, [(date(2024, 1, 2), K.SPY, q)], margin=False), date(2024, 1, 2), date(2024, 12, 31))
    assert r.status == "completed", r.error
    eq = pd.DataFrame(rows(out, "equity.csv"))
    equity, bench = eq["equity"].astype(float), eq["benchmark"].astype(float)
    days = [date.fromisoformat(d) for d in eq["day"]]
    first = DataPortal(store).session_offset(days[0], -1)
    base = DataPortal(store).prices([K.SPY], ("close",), first=first, last=first, adjust="total")["close"].iloc[0]
    r_s = np.r_[equity.iloc[0] / CASH - 1, (equity / equity.shift()).iloc[1:] - 1]
    r_b = np.r_[bench.iloc[0] / base - 1, (bench / bench.shift()).iloc[1:] - 1]
    bm = benchmark(store)
    rf = np.array([(bm(d) or 0.0) for d in [first, *days[:-1]]]) / 252
    x, y = r_b - rf, r_s - rf
    beta = np.cov(x, y, ddof=1)[0, 1] / np.var(x, ddof=1)
    alpha = (y - beta * x).mean() * 252
    assert 0.4 < beta < 0.6
    assert stat(out, "Beta") == f"{beta:.2f}" and stat(out, "Alpha (Annual)") == f"{alpha * 100:.2f}%"


def test_the_report_draws_which_side_made_the_money(runner, store):
    r, _ = runner(strategy(store, [(date(2024, 3, 4), K.SPY, -50)]), date(2024, 3, 1), date(2024, 3, 15))
    assert r.status == "completed", r.error
    from quantlab.engine import report
    page = report.write(r.run_dir).read_text()
    assert "Which side made the money?" in page and "pnl-chart" in page
    r, _ = runner(strategy(store, [(date(2024, 3, 4), K.SPY, 50)], margin=False), date(2024, 3, 1), date(2024, 3, 15))
    assert "Which side made the money?" not in report.write(r.run_dir).read_text()


def test_a_paper_segment_counts_from_what_it_inherited(store, tmp_path, runner):
    """A paper segment seeded with 150,000 cash and 50 SPY short at 500 starts at 125,000; it covers on its last day. The
    short side's profit is from that 500, not from zero: the sides add up to the equity less 125,000 every day."""
    project = runner.project(strategy(store, [(date(2024, 12, 30), K.SPY, 50)]), name="seeded_short")
    initial = {"cash": 150_000.0, "positions": [{"sid": K.SPY, "quantity": -50, "avg_price": 500.0}]}
    r = run_algorithm(project, store=store, start=date(2024, 12, 24), end=date(2024, 12, 31), run_dir=tmp_path / "run",
                      objects_dir=tmp_path / "objects", run_id="seeded_short", paper=True, initial=initial)
    assert r.status == "completed", r.error
    eq = rows(r, "equity.csv")
    assert len(eq) >= 3
    for row in eq:
        parts = float(row["long_pnl"]) + float(row["short_pnl"]) + float(row["interest_pnl"])
        assert parts == pytest.approx(float(row["equity"]) - 125_000.0), row["day"]
    assert float(eq[-1]["long_pnl"]) == 0
