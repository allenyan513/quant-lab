"""Exposure of a run that holds shorts (quantlab/engine/statistics.py, brokerage.DayRecord, report.py). Fake data only.

Net exposure (Max / Average Exposure: holdings / equity, shorts negative) hides a long-short book: 100% long and 100% short is
0% net. A run that held a short also gets, from equity.csv's long and short columns:

    Gross exposure   (long + |short|) / equity after each close: max and average
    Long exposure    long / equity, average          Short exposure   |short| / equity, average

A long-only run's files and statistics stay exactly as they were (no columns, no statistics). The columns themselves are checked
day by day against the holdings in every reconcile (tests/engine/ledger.py), across all the short-selling and margin tests.
"""
import json
import math
from datetime import date

from ledger import close, reconcile, rows, stat, strategy

from quantlab.engine import report
from quantlab.testing import cases as K

MON = date(2024, 3, 4)


def pct(x: float) -> str:
    return f"{x:.2%}"


def test_long_short_exposure_worked_by_hand(runner, store):
    """Long 100 SPY and short 300 DIVIDEND_PAYER from Monday: each close's long, short, gross and net exposure from the closes."""
    r, out = runner(strategy(store, [(MON, K.SPY, 100), (MON, K.DIVIDEND_PAYER, -300)]), date(2024, 3, 1), date(2024, 3, 8))
    assert r.status == "completed", r.error
    got = reconcile(store, out)
    long, short, net = [], [], []
    for d, equity, pos in got["closes"]:
        if not pos:
            continue
        lv, sv = 100 * close(store, K.SPY, d), 300 * close(store, K.DIVIDEND_PAYER, d)
        long.append(lv / equity), short.append(sv / equity), net.append((lv - sv) / equity)
    gross = [a + b for a, b in zip(long, short, strict=True)]
    days = len(rows(out, "equity.csv"))                       # the Friday before the first trade counts too: 0 on every side
    assert stat(out, "Max Gross Exposure") == pct(max(gross))
    assert stat(out, "Average Gross Exposure") == pct(sum(gross) / days)
    assert stat(out, "Average Long Exposure") == pct(sum(long) / days)
    assert stat(out, "Average Short Exposure") == pct(sum(short) / days)
    assert stat(out, "Max Exposure") == pct(max([*net, 0.0]))  # net keeps its meaning: here negative, so the flat Friday's 0% is the max
    assert math.isclose(max(gross), max(long) + max(short), rel_tol=0.05)


def test_a_long_only_run_is_unchanged(runner, store):
    """A long-only margin run: equity.csv keeps its four columns and there are no side statistics."""
    r, out = runner(strategy(store, [(MON, K.SPY, 100)]), date(2024, 3, 1), date(2024, 3, 8))
    assert r.status == "completed", r.error
    assert list(rows(out, "equity.csv")[0]) == ["day", "cash", "holdings", "equity", "benchmark"]
    st = out.run_json()["statistics"]
    assert not any(k in st for k in ("Max Gross Exposure", "Average Gross Exposure", "Average Long Exposure", "Average Short Exposure"))


def test_a_short_that_ends_keeps_the_columns_for_every_day(runner, store):
    """Short on Monday, covered on Wednesday: the columns are there for every day, the short side 0 once covered."""
    r, out = runner(strategy(store, [(MON, K.SPY, -50), (date(2024, 3, 6), K.SPY, 50)]), date(2024, 3, 1), date(2024, 3, 8))
    assert r.status == "completed", r.error
    eq = rows(out, "equity.csv")
    assert all("short" in x for x in eq) and float(eq[-1]["short"]) == 0 and float(eq[2]["short"]) < 0
    reconcile(store, out)


def test_the_report_draws_gross_long_and_short(runner, store):
    r, out = runner(strategy(store, [(MON, K.SPY, 100), (MON, K.DIVIDEND_PAYER, -300)]), date(2024, 3, 1), date(2024, 3, 8))
    assert r.status == "completed", r.error
    page = report.write(out.run_dir).read_text()
    payload = json.loads(page.split('<script type="application/json" id="report-data">')[1].split("</script>")[0])
    exposure = next(c for c in payload["charts"] if c["kind"] == "exposure")
    assert list(exposure["series"]) == ["Gross", "Long", "Short"]
    _, gross = exposure["series"]["Gross"][-1]
    _, long = exposure["series"]["Long"][-1]
    _, short = exposure["series"]["Short"][-1]
    assert math.isclose(gross, long + short) and short > 0 and "Gross the two added" in page
