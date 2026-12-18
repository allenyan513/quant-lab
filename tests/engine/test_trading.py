"""Trading (quantlab/engine/brokerage.py): orders, fills at the open price, fees and slippage, splits, dividends, delisting, equity and statistics.
Prices are all looked up from the fake data (DataPortal fully visible: used in the tests to compute "what it should be")."""
import csv
import json
import math
from datetime import date

import pytest
from ledger import reconcile

from quantlab.core.errors import NotSupported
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
class T(Algorithm):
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
    held = json.loads((out.run_dir / "positions.json").read_text())          # the holdings at the end, as a paper day has them
    assert held["day"] == "2024-03-06" and [(x["symbol"], x["quantity"], x["since"]) for x in held["positions"]] == [("SPY", 6.0, "2024-03-04")]
    x = held["positions"][0]
    assert x["value"] == pytest.approx(6 * x["price"]) and x["weight"] == pytest.approx(x["value"] / held["equity"])


def test_set_holdings_and_liquidate(runner, store):
    code = NO_COST.join(["""
class T(Algorithm):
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
    st = out.run_json()["statistics"]                                         # half in stock, the rest in cash, then all cash
    assert 49 < float(st["Max Exposure"].rstrip("%")) <= 50 and float(st["Average Exposure"].rstrip("%")) < 50
    assert st["Days With Negative Cash"] == "0"


def test_exposure_statistics_show_borrowing():
    """Holdings / equity after each close, and the days that ended on borrowed cash (#401): a run at 130% shows it."""
    import pandas as pd

    from quantlab.engine.statistics import summarize
    days = pd.date_range("2024-01-02", periods=4, freq="B").date
    equity = pd.Series([100.0, 100.0, 110.0, 100.0], index=days)
    cash = pd.Series([100.0, -30.0, -30.0, 0.0], index=days)          # all cash, then 130% and 127% exposure, then fully invested
    st, _ = summarize(equity, 100.0, cash=cash)
    assert st["Max Exposure"] == "130.00%" and st["Days With Negative Cash"] == "2"
    assert st["Average Exposure"] == f"{(0 + 1.3 + 140 / 110 + 1) / 4 * 100:.2f}%"
    assert "Max Exposure" not in summarize(equity, 100.0)[0]         # no cash given: no exposure statistics


@pytest.mark.slow
def test_buy_and_hold_equals_shares_times_close_plus_dividends(runner, store):
    """With no fees and slippage, each day's total assets = cash + shares x close, and dividends go into cash on the ex-date."""
    sid = K.DIVIDEND_PAYER
    code = NO_COST.join(["""
class T(Algorithm):
    def initialize(self):
""", f"""
        self.s = self.symbol_of_sid = None
        self.add_universe(lambda f: [x.symbol for x in f if x.symbol.id.sid == {sid}] or Universe.UNCHANGED)
        self.schedule.on(self.date_rules.on(2023, 1, 4), self.time_rules.at(9, 0), self.buy)
    def buy(self):
        s = [x for x in self.securities.keys() if x.id.sid == {sid}][0]
        self.market_order(s, 100)
"""])
    r, out = runner(code, date(2023, 1, 3), date(2023, 6, 30))           # half a year: two dividends (a year took 12 s)
    assert r.status == "completed", r.error
    p = DataPortal(store)
    divs = p.table("dividends", ["ex_date", "amount"], "sid = ? and ex_date > ? and ex_date <= ?",
                   [sid, date(2023, 1, 4), date(2023, 6, 30)])
    assert len(divs) >= 2, "the fake data pays a dividend every quarter"
    buy = bar(store, sid, date(2023, 1, 4))
    earned = reconcile(store, out, margin=False)["earned"]               # interest on the idle cash, checked day by day there
    assert earned > 0 and out.run_json()["statistics"]["Interest Earned"] == f"${earned:,.0f}"
    cash = 100_000 - 100 * buy + 100 * float(divs["amount"].sum()) + earned
    eq = rows(out, "equity.csv")
    last = bar(store, sid, date(2023, 6, 30), "close")
    assert float(eq[-1]["cash"]) == pytest.approx(cash)
    assert float(eq[-1]["equity"]) == pytest.approx(cash + 100 * last)
    assert out.run_json()["statistics"]["Dividends"] == f"${100 * float(divs['amount'].sum()):,.0f}"


def test_split_multiplies_shares_and_keeps_value(runner, store):
    """One-for-four split: shares become 4x, cost becomes 1/4, the market value of the holding does not jump."""
    sid = K.SPLIT_4_FOR_1
    code = NO_COST.join(["""
class T(Algorithm):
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
    """A delisting record (last trading day 2023-06-30): closed out on the first day after it with no price, at the last close. An order placed after delisting has no open price and is cancelled."""
    sid = K.DELISTED
    code = NO_COST.join(["""
class T(Algorithm):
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
    assert t[-1]["tag"] == "delisting liquidation" and float(t[-1]["quantity"]) == -10 and t[-1]["day"] == "2023-07-03"
    assert float(t[-1]["price"]) == pytest.approx(bar(store, sid, K.DELIST_DATE, "close"))

    late = """
class L(Algorithm):
    def initialize(self):
        self.s = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.on(2024, 3, 4), self.time_rules.at(9, 0), lambda: self.market_order(self.symbol("ZZZZ"), 5))
"""
    r, out = runner(late, date(2024, 3, 1), date(2024, 3, 5))
    assert r.status == "completed" and "cannot find ZZZZ" in out.log()


def test_order_ticket_cancel_and_open_orders(runner):
    code = """
class T(Algorithm):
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
class Q(Algorithm):
    def initialize(self):
        self.add_equity("SPY")
"""
    r, out = runner(code, date(2024, 3, 1), date(2024, 3, 6))
    assert r.status == "completed"
    assert not (out.run_dir / "equity.csv").exists() and "Sharpe Ratio" not in out.run_json()["statistics"]


def test_research_book_cannot_trade(store):
    from quantlab.engine.research_book import ResearchBook
    qb = ResearchBook(store)
    with pytest.raises(NotSupported):
        qb.market_order("SPY", 1)


def test_split_keeps_whole_shares_and_pays_the_fraction_in_cash(runner, store):
    """1005 shares through a 1-for-10 reverse split: 100 shares stay, the 0.5 share is paid in cash at the last close x 10 (brokers' cash in lieu)."""
    sid = K.REVERSE_SPLIT
    code = NO_COST.join(["""
class T(Algorithm):
    def initialize(self):
""", f"""
        self.add_universe(lambda f: [x.symbol for x in f if x.symbol.id.sid == {sid}] or Universe.UNCHANGED)
        self.schedule.on(self.date_rules.on(2021, 2, 25), self.time_rules.at(9, 0), self.buy)
        self.schedule.on(self.date_rules.on(2021, 3, 1), self.time_rules.at(9, 0), self.look)
        self.schedule.on(self.date_rules.on(2021, 3, 1), self.time_rules.at(12, 0), self.look)
    def sym(self):
        return [x for x in self.securities.keys() if x.id.sid == {sid}][0]
    def buy(self):
        self.market_order(self.sym(), 1005)
    def look(self):
        self.log(f"held {{self.portfolio[self.sym()].quantity:g}} cash {{self.portfolio.cash:.6f}}")
"""])
    r, out = runner(code, date(2021, 2, 24), date(2021, 3, 2))
    assert r.status == "completed", r.error
    said = [line.split("held ")[1] for line in out.log().splitlines() if "held " in line]
    (q0, c0), (q1, c1) = [(float(x.split()[0]), float(x.split()[2])) for x in said]
    assert (q0, q1) == (1005, 100)
    last_close = bar(store, sid, date(2021, 2, 26), "close")
    assert c1 - c0 == pytest.approx(0.5 * last_close * 10, rel=1e-6)
    assert "share paid in cash" in out.log()


def test_order_filled_on_split_day_is_resized_not_blocked(runner, store):
    """An order that fills at the open on the 10-for-1 reverse-split day: shares shrink to 1/10 with the split, and the price guard does not block (there is a split record that day)."""
    sid = K.REVERSE_SPLIT
    code = NO_COST.join(["""
class T(Algorithm):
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
class T(Algorithm):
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
class T(Algorithm):
    def initialize(self):
        self.set_start_date(2024, 12, 2)
        self.add_equity("SPY")
"""
    r, out = runner(code, None, None)
    assert r.status == "completed", r.error
    last = DataPortal(store).sessions()[-1]
    assert out.run_json()["end"] == last.isoformat() and "running to the last day of data" in out.log()


# -- The close: bad-price guard, blanked prices, halts and delistings (#325 items 39, 40) --

HOLD_RSP = NO_COST.join(["""
class T(Algorithm):
    def initialize(self):
""", """
        self.s = self.add_equity("RSP").symbol
        self.schedule.on(self.date_rules.on(2024, 3, 4), self.time_rules.at(9, 0), lambda: self.market_order(self.s, 10))
"""])


def _edit_closes(store, sid, days, change):
    """A copy of the fake store where `sid`'s rows on `days` are changed: change(row frame) -> frame (or drops them)."""
    from quantlab.data.store import Store
    year = str(days[0].year)
    px = store.read("prices_daily", where="date >= ? and date <= ?", params=[date(int(year), 1, 1), date(int(year), 12, 31)])
    hit = (px["sid"] == sid) & px["date"].dt.date.isin(days)
    px = change(px, hit)
    txn = store.begin("test edit")
    txn.write("prices_daily", px, partition=year)
    return Store(store.root, txn.commit())


def _marks(out):
    return {x["day"]: float(x["holdings"]) for x in rows(out, "equity.csv")}


def test_a_bad_close_is_held_back_and_equity_keeps_the_last_good_one(runner, fresh_store, store):
    bad = date(2024, 3, 6)
    s = _edit_closes(fresh_store, K.RSP, [bad], lambda px, hit: px.assign(close=px["close"].where(~hit, px["close"] * 10)))
    r, out = runner(HOLD_RSP, date(2024, 3, 1), date(2024, 3, 8), store=s)
    assert r.status == "completed", r.error
    eq = _marks(out)
    assert eq["2024-03-06"] == pytest.approx(10 * bar(store, K.RSP, date(2024, 3, 5), "close"))   # yesterday's close, not 10x
    assert eq["2024-03-07"] == pytest.approx(10 * bar(store, K.RSP, date(2024, 3, 7), "close"))   # back to normal
    assert "the data may be wrong; marked at" in out.log()


def test_a_close_that_stays_outside_the_band_is_accepted_as_a_real_move(runner, fresh_store, store):
    days = [date(2024, 3, 6), date(2024, 3, 7), date(2024, 3, 8)]
    s = _edit_closes(fresh_store, K.RSP, days, lambda px, hit: px.assign(close=px["close"].where(~hit, px["close"] / 10)))
    r, out = runner(HOLD_RSP, date(2024, 3, 1), date(2024, 3, 8), store=s)
    assert r.status == "completed", r.error
    eq, good = _marks(out), bar(store, K.RSP, date(2024, 3, 5), "close")
    assert eq["2024-03-06"] == eq["2024-03-07"] == pytest.approx(10 * good)
    assert eq["2024-03-08"] == pytest.approx(bar(store, K.RSP, date(2024, 3, 8), "close"))      # 10 shares at a tenth
    assert "taking" in out.log() and "as a real move" in out.log()


def test_prices_judged_wrong_dont_look_like_a_delisting(runner, fresh_store, store, monkeypatch):
    """Blanked by a reviewer (wrong_values) for more days than a halt may last: still held, valued at the last close."""
    import pandas as pd

    from quantlab.data.store import Store
    from quantlab.engine import brokerage
    monkeypatch.setattr(brokerage, "HALT_LIMIT", 2)
    days = [date(2024, 3, 6), date(2024, 3, 7), date(2024, 3, 8)]
    txn = fresh_store.begin("verdicts")
    txn.write("wrong_values", pd.DataFrame({"kind": "price", "sid": K.RSP, "date": pd.to_datetime(days)}))
    s = Store(fresh_store.root, txn.commit())
    r, out = runner(HOLD_RSP, date(2024, 3, 1), date(2024, 3, 11), store=s)
    assert r.status == "completed", r.error
    eq = _marks(out)
    assert eq["2024-03-08"] == pytest.approx(10 * bar(store, K.RSP, date(2024, 3, 5), "close"))
    assert eq["2024-03-11"] == pytest.approx(10 * bar(store, K.RSP, date(2024, 3, 11), "close"))
    assert "Delisted" not in out.log()


def test_a_dividend_judged_wrong_is_not_paid(runner, fresh_store, store):
    """A dividend in wrong_values (a person judged the amount wrong, or the data left it out as suspect,
    quantlab/data/settle.py) is not in DataPortal.rows_on, so the broker never sees it, even one below the price that the
    broker's own guard would pay."""
    import pandas as pd

    from quantlab.data.store import Store
    sid = K.DIVIDEND_PAYER
    ex = DataPortal(store).table("dividends", ["ex_date"], "sid = ? and ex_date >= ? and ex_date <= ?",
                                 [sid, date(2024, 3, 1), date(2024, 3, 31)])["ex_date"].iloc[0].date()
    txn = fresh_store.begin("verdicts")
    txn.write("wrong_values", pd.DataFrame({"kind": ["dividend"], "sid": [sid], "date": [pd.Timestamp(ex)]}))
    s = Store(fresh_store.root, txn.commit())
    code = NO_COST.join(["""
class T(Algorithm):
    def initialize(self):
""", f"""
        self.add_universe(lambda f: [x.symbol for x in f if x.symbol.id.sid == {sid}] or Universe.UNCHANGED)
        self.schedule.on(self.date_rules.on(2024, 3, 4), self.time_rules.at(9, 0), self.buy)
    def buy(self):
        self.market_order([x for x in self.securities.keys() if x.id.sid == {sid}][0], 100)
"""])
    r, out = runner(code, date(2024, 3, 1), ex + pd.Timedelta(days=3), store=s)
    assert r.status == "completed", r.error
    got = reconcile(s, out)                             # the ledger reads dividends through the portal, which leaves it out too
    assert float(rows(out, "equity.csv")[-1]["cash"]) == pytest.approx(100_000 - 100 * bar(store, sid, date(2024, 3, 4)) + got["earned"])
    assert out.run_json()["statistics"]["Dividends"] == "$0"


def test_a_halt_with_no_delisting_record_is_held_then_closed_out_with_costs(runner, fresh_store, store, monkeypatch):
    from quantlab.engine import brokerage
    monkeypatch.setattr(brokerage, "HALT_LIMIT", 3)
    days = [date(2024, 3, 6), date(2024, 3, 7), date(2024, 3, 8), date(2024, 3, 11)]
    s = _edit_closes(fresh_store, K.RSP, days, lambda px, hit: px[~hit])
    code = HOLD_RSP.replace(NO_COST, "\n")                                   # default fees and slippage
    r, out = runner(code, date(2024, 3, 1), date(2024, 3, 12), store=s)
    assert r.status == "completed", r.error
    last = bar(store, K.RSP, date(2024, 3, 5), "close")
    assert _marks(out)["2024-03-07"] == pytest.approx(10 * last)            # day 2 of the halt: still held at the last close
    t = rows(out, "trades.csv")[-1]
    assert (t["day"], t["tag"], float(t["quantity"])) == ("2024-03-08", "delisting liquidation", -10)
    assert float(t["price"]) < last and float(t["fee"]) > 0                  # slippage and the usual fee
    assert "no delisting record" in out.log()
