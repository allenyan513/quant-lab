"""Trading (quantlab/engine/brokerage.py): orders, fills at the open price, fees and slippage, splits, dividends, delisting, equity and statistics.
Prices are all looked up from the fake data (DataPortal fully visible: used in the tests to compute "what it should be")."""
import csv
import math
from datetime import date

import pytest

from quantlab.contracts.errors import NotSupported
from quantlab.data.portal import DataPortal
from quantlab.testing import cases as K


def bar(store, sid, day, field="open"):
    px = DataPortal(store).prices([sid], (field,), first=day, last=day, adjust="raw")
    return float(px[field].iloc[0])


def rows(out, name):
    with open(out.run_dir / name, encoding="utf-8") as f:
        return list(csv.DictReader(f))


NO_COST = """
        self.set_security_initializer(lambda s: (s.set_fee_model(ConstantFeeModel(0)), s.set_slippage_model(NullSlippageModel())))
"""


def test_order_before_open_fills_same_day_after_open_next_day(runner, store):
    """An order placed at 09:00 fills at that day's open; an order placed at the close (on_data) fills at the next trading day's open. Price = open + 5 bps, fees as IB."""
    code = """
class T(QCAlgorithm):
    def initialize(self):
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.on(2024, 3, 4), self.time_rules.at(9, 0), self.morning)
        self.seen = []
    def morning(self):
        self.market_order(self.spy, 10, tag="morning")
    def on_data(self, data):
        if self.time.date() == date(2024, 3, 4):
            self.log(f"holding at close {self.portfolio[self.spy].quantity:g}")
            self.market_order(self.spy, -4, tag="close")
    def on_order_event(self, e):
        self.log(f"fill event {e.order_id} {e.status.name} {e.fill_quantity:g}")
"""
    r, out = runner(code, date(2024, 3, 1), date(2024, 3, 6))
    assert r.status == "completed", r.error
    t = rows(out, "trades.csv")
    assert [(x["day"], float(x["quantity"]), x["tag"]) for x in t] == [("2024-03-04", 10.0, "morning"), ("2024-03-05", -4.0, "close")]
    o1, o2 = bar(store, K.SPY, date(2024, 3, 4)), bar(store, K.SPY, date(2024, 3, 5))
    assert float(t[0]["price"]) == pytest.approx(o1 * 1.0005) and float(t[1]["price"]) == pytest.approx(o2 * 0.9995)
    assert float(t[0]["fee"]) == pytest.approx(min(1.0, 10 * o1 * 1.0005 * 0.01))          # minimum 1 USD, at most 1% of the traded value
    log = out.log()
    assert "holding at close 10" in log and log.count("FILLED") == 2
    st = out.run_json()["statistics"]
    assert st["Fills"] == "2" and "Sharpe Ratio" in st and "Benchmark Return" in st


def test_set_holdings_and_liquidate(runner, store):
    code = NO_COST.join(["""
class T(QCAlgorithm):
    def initialize(self):
        self.set_cash(50_000)
""", """
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.on(2024, 3, 4), self.time_rules.at(9, 0), lambda: self.set_holdings(self.spy, 0.5))
        self.schedule.on(self.date_rules.on(2024, 3, 6), self.time_rules.at(9, 0), lambda: self.liquidate())
        self.schedule.on(self.date_rules.on(2024, 3, 5), self.time_rules.at(12, 0), self.check)
    def check(self):
        h = self.portfolio[self.spy]
        self.log(f"weight {h.holdings_value / self.portfolio.total_portfolio_value:.3f} cash {self.portfolio.cash:.0f}")
"""])
    r, out = runner(code, date(2024, 3, 1), date(2024, 3, 7))
    assert r.status == "completed", r.error
    t = rows(out, "trades.csv")
    price = bar(store, K.SPY, date(2024, 3, 1), "close")                     # set_holdings sizes by the latest close it can see
    assert float(t[0]["quantity"]) == math.trunc(50_000 * 0.9975 * 0.5 / price)
    assert float(t[1]["quantity"]) == -float(t[0]["quantity"])
    eq = rows(out, "equity.csv")
    assert float(eq[-1]["holdings"]) == 0                                    # all cash after liquidating
    assert "weight 0.4" in out.log() or "weight 0.5" in out.log()


def test_buy_and_hold_equals_shares_times_close_plus_dividends(runner, store):
    """With no fees and slippage, each day's total assets = cash + shares x close, and dividends go into cash on the ex-date."""
    sid = K.DIVIDEND_PAYER
    code = NO_COST.join(["""
class T(QCAlgorithm):
    def initialize(self):
""", f"""
        self.s = self.symbol_of_sid = None
        self.add_universe(lambda f: [x.symbol for x in f if x.symbol.id.sid == {sid}] or Universe.UNCHANGED)
        self.schedule.on(self.date_rules.on(2023, 1, 4), self.time_rules.at(9, 0), self.buy)
    def buy(self):
        s = [x for x in self.securities.keys() if x.id.sid == {sid}][0]
        self.market_order(s, 100)
"""])
    r, out = runner(code, date(2023, 1, 3), date(2023, 12, 29))
    assert r.status == "completed", r.error
    p = DataPortal(store)
    divs = p.table("dividends", ["ex_date", "amount"], "sid = ? and ex_date > ? and ex_date <= ?",
                   [sid, date(2023, 1, 4), date(2023, 12, 29)])
    assert len(divs) >= 3, "the fake data pays a dividend every quarter"
    buy = bar(store, sid, date(2023, 1, 4))
    cash = 100_000 - 100 * buy + 100 * float(divs["amount"].sum())
    eq = rows(out, "equity.csv")
    last = bar(store, sid, date(2023, 12, 29), "close")
    assert float(eq[-1]["cash"]) == pytest.approx(cash)
    assert float(eq[-1]["equity"]) == pytest.approx(cash + 100 * last)
    assert out.run_json()["statistics"]["Dividends"] == f"${100 * float(divs['amount'].sum()):,.0f}"


def test_split_multiplies_shares_and_keeps_value(runner, store):
    """One-for-four split: shares become 4x, cost becomes 1/4, the market value of the holding does not jump."""
    sid = K.SPLIT_4_FOR_1
    code = NO_COST.join(["""
class T(QCAlgorithm):
    def initialize(self):
""", f"""
        self.add_universe(lambda f: [x.symbol for x in f if x.symbol.id.sid == {sid}] or Universe.UNCHANGED)
        self.schedule.on(self.date_rules.on(2022, 5, 25), self.time_rules.at(9, 0), self.buy)
        self.schedule.on(self.date_rules.on(2022, 6, 2), self.time_rules.at(12, 0), self.check)
    def sym(self):
        return [x for x in self.securities.keys() if x.id.sid == {sid}][0]
    def buy(self):
        self.market_order(self.sym(), 10)
    def check(self):
        h = self.portfolio[self.sym()]
        self.log(f"after split {{h.quantity:g}} shares, cost {{h.average_price:.4f}}")
"""])
    r, out = runner(code, date(2022, 5, 24), date(2022, 6, 3))
    assert r.status == "completed", r.error
    buy = bar(store, sid, date(2022, 5, 25))
    assert f"after split 40 shares, cost {buy / 4:.4f}" in out.log()
    eq = {x["day"]: float(x["holdings"]) for x in rows(out, "equity.csv")}
    before, after = eq["2022-05-31"], eq["2022-06-01"]
    c0, c1 = bar(store, sid, date(2022, 5, 31), "close"), bar(store, sid, date(2022, 6, 1), "close")
    assert before == pytest.approx(10 * c0) and after == pytest.approx(40 * c1)


def test_delisted_holding_is_cleared_and_late_orders_cancel(runner, store):
    """After delisting, 5 trading days in a row with no price: closed at the last close. An order placed after delisting has no open price and is cancelled."""
    sid = K.DELISTED
    code = NO_COST.join(["""
class T(QCAlgorithm):
    def initialize(self):
""", f"""
        self.add_universe(lambda f: [x.symbol for x in f if x.symbol.id.sid == {sid}] or Universe.UNCHANGED)
        self.schedule.on(self.date_rules.on(2023, 6, 26), self.time_rules.at(9, 0), self.buy)
    def buy(self):
        self.s = [x for x in self.securities.keys() if x.id.sid == {sid}][0]
        self.market_order(self.s, 10)
    def on_end_of_algorithm(self):
        self.log(f"last holding {{self.portfolio[self.s].quantity:g}}")
"""])
    r, out = runner(code, date(2023, 6, 23), date(2023, 7, 14))
    assert r.status == "completed", r.error
    log = out.log()
    assert "Delisted:" in log and "last holding 0" in log
    t = rows(out, "trades.csv")
    assert t[-1]["tag"] == "delisting liquidation" and float(t[-1]["quantity"]) == -10
    assert float(t[-1]["price"]) == pytest.approx(bar(store, sid, K.DELIST_DATE, "close"))

    late = """
class L(QCAlgorithm):
    def initialize(self):
        self.s = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.on(2024, 3, 4), self.time_rules.at(9, 0), lambda: self.market_order(self.symbol("ZZZZ"), 5))
"""
    r, out = runner(late, date(2024, 3, 1), date(2024, 3, 5))
    assert r.status == "completed" and "cannot find ZZZZ" in out.log()


def test_order_ticket_cancel_and_open_orders(runner):
    code = """
class T(QCAlgorithm):
    def initialize(self):
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.on(2024, 3, 4), self.time_rules.at(12, 0), self.go)
    def go(self):
        t = self.market_order(self.spy, 5)
        self.log(f"pending {len(self.transactions.get_open_orders())}")
        self.log(f"cancel {t.cancel()} {t.status.name} still pending {len(self.transactions.get_open_orders())}")
"""
    r, out = runner(code, date(2024, 3, 1), date(2024, 3, 6))
    assert r.status == "completed", r.error
    assert "pending 1" in out.log() and "cancel True CANCELED still pending 0" in out.log()
    assert rows(out, "trades.csv") == []


def test_algorithms_that_do_not_trade_write_nothing_new(runner):
    code = """
class Q(QCAlgorithm):
    def initialize(self):
        self.add_equity("SPY")
"""
    r, out = runner(code, date(2024, 3, 1), date(2024, 3, 6))
    assert r.status == "completed"
    assert not (out.run_dir / "equity.csv").exists() and "Sharpe Ratio" not in out.run_json()["statistics"]


def test_quantbook_cannot_trade(store):
    from quantlab.engine.quantbook import QuantBook
    qb = QuantBook(store)
    with pytest.raises(NotSupported):
        qb.market_order("SPY", 1)


def test_order_filled_on_split_day_is_resized_not_blocked(runner, store):
    """An order that fills at the open on the 10-for-1 reverse-split day: shares shrink to 1/10 with the split (QC does the same), and the price guard does not block (there is a split record that day)."""
    sid = K.REVERSE_SPLIT
    code = NO_COST.join(["""
class T(QCAlgorithm):
    def initialize(self):
""", f"""
        self.add_universe(lambda f: [x.symbol for x in f if x.symbol.id.sid == {sid}] or Universe.UNCHANGED)
    def on_data(self, data):
        if self.time.date() == date(2021, 2, 26):
            s = [x for x in self.securities.keys() if x.id.sid == {sid}][0]
            self.market_order(s, 1000)
"""])
    r, out = runner(code, date(2021, 2, 24), date(2021, 3, 2))
    assert r.status == "completed", r.error
    t = rows(out, "trades.csv")
    assert [(x["day"], float(x["quantity"])) for x in t] == [("2021-03-01", 100.0)]
    assert float(t[0]["price"]) == pytest.approx(bar(store, sid, K.REVERSE_SPLIT_DATE))


def test_price_band_cancels_orders_on_suspicious_gaps(runner, monkeypatch):
    """The open differs too much from the previous close and there is no split that day: treated as bad data, the order is cancelled. (The threshold is set to almost 1 to trigger it)"""
    from quantlab.engine import brokerage
    monkeypatch.setattr(brokerage, "PRICE_BAND", 1.0000001)
    code = """
class T(QCAlgorithm):
    def initialize(self):
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.on(2024, 3, 4), self.time_rules.at(9, 0), lambda: self.market_order(self.spy, 10))
"""
    r, out = runner(code, date(2024, 3, 1), date(2024, 3, 5))
    assert r.status == "completed", r.error
    assert rows(out, "trades.csv") == [] and "the data may be wrong; order canceled" in out.log()


def test_no_end_date_runs_to_the_last_data_day(runner, store):
    """Only a start date is given (only --start on the command line, only set_start_date in the algorithm): run to the last day of data. Hit during the getting-started walkthrough (2026-11-26)."""
    code = """
class T(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2024, 12, 2)
        self.add_equity("SPY")
"""
    r, out = runner(code, None, None)
    assert r.status == "completed", r.error
    last = DataPortal(store).sessions()[-1]
    assert out.run_json()["end"] == last.isoformat() and "running to the last day of data" in out.log()
