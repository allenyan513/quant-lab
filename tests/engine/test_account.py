"""The account (quantlab/engine/brokerage.py, #401): a cash account by default, which rejects buys beyond its cash and shorts;
a margin account only when chosen, up to its leverage, paying interest on negative cash. Fake data only."""
import csv
import json
import math
from datetime import date

import pytest

from quantlab.data.portal import DataPortal
from quantlab.engine.api import run_algorithm
from quantlab.engine.brokerage import CREDIT_SPREAD, DEBIT_SPREAD, INTEREST_DAYS
from quantlab.testing import cases as K

NO_COST = "        self.set_security_initializer(lambda s: (s.set_fee_model(ConstantFeeModel(0)), s.set_slippage_model(NullSlippageModel())))\n"
EVENTS = """
    def on_order_event(self, e):
        self.log(f"event {e.order_id} {e.status.name} {e.fill_quantity:g} {e.message}")
"""


def bar(store, sid, day, field="open"):
    px = DataPortal(store).prices([sid], (field,), first=day, last=day, adjust="raw")
    return float(px[field].iloc[0])


def rows(out, name):
    with open(out.run_dir / name, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def ticker(store, sid) -> str:
    return str(DataPortal(store).securities().loc[sid, "symbol_pub"])


def algo(body: str, setup: str = "") -> str:
    return ("\nclass T(Algorithm):\n    def initialize(self):\n        self.set_cash(100_000)\n" + NO_COST + setup
            + '        self.spy = self.add_equity("SPY").symbol\n'
            + "        self.schedule.on(self.date_rules.on(2024, 3, 4), self.time_rules.at(9, 0), self.go)\n"
            + "    def go(self):\n" + body + EVENTS)


def test_the_default_account_is_cash_and_rejects_a_buy_beyond_its_cash(runner, store):
    price = bar(store, K.SPY, date(2024, 3, 1), "close")
    shares = math.trunc(150_000 / price)                                    # 1.5x the cash
    r, out = runner(algo(f"        self.market_order(self.spy, {shares})\n"), date(2024, 3, 1), date(2024, 3, 6))
    assert r.status == "completed", r.error
    log = out.log()
    assert "INVALID 0 insufficient buying power" in log and "a cash account does not borrow" in log
    assert not rows(out, "trades.csv")
    st = out.run_json()["statistics"]
    assert st["Days With Negative Cash"] == "0" and "Margin Interest" not in st


def test_a_cash_account_cannot_short(runner):
    r, out = runner(algo("        self.market_order(self.spy, -10)\n"), date(2024, 3, 1), date(2024, 3, 6))
    assert r.status == "completed", r.error
    assert "INVALID 0 a cash account cannot sell short" in out.log() and not rows(out, "trades.csv")


def test_sales_waiting_free_the_cash_for_buys_at_the_same_open(runner, store):
    """Fully in SPY, then at one 09:00 sell it all and buy another stock with all the money: the buy is checked against the sale's
    proceeds and both fill at the same open, the sale first."""
    code = f"""
class T(Algorithm):
    def initialize(self):
        self.spy = self.add_equity("SPY").symbol
        self.other = self.add_equity("{ticker(store, K.DIVIDEND_PAYER)}").symbol
        self.schedule.on(self.date_rules.on(2024, 3, 4), self.time_rules.at(9, 0), lambda: self.set_holdings(self.spy, 1.0))
        self.schedule.on(self.date_rules.on(2024, 3, 6), self.time_rules.at(9, 0),
                         lambda: self.set_holdings([PortfolioTarget(self.spy, 0), PortfolioTarget(self.other, 1.0)]))
""" + EVENTS
    r, out = runner(code, date(2024, 3, 1), date(2024, 3, 8))
    assert r.status == "completed", r.error
    t = rows(out, "trades.csv")
    assert [(x["day"], x["symbol"] == "SPY", float(x["quantity"]) > 0) for x in t] == [
        ("2024-03-04", True, True), ("2024-03-06", True, False), ("2024-03-06", False, True)]
    assert "INVALID" not in out.log() and "CANCELED" not in out.log()
    assert all(float(x["cash"]) >= 0 for x in rows(out, "equity.csv"))


def test_a_buy_the_open_makes_too_dear_is_cut_to_what_the_cash_pays(runner, store):
    """Checked at the last close, the open is higher: the buy fills the whole shares the cash pays for, never on credit."""
    p = DataPortal(store)
    days = [d.date() for d in p.prices([K.SPY], ("close",), first=date(2024, 3, 1), last=date(2024, 6, 28), adjust="raw")
            .index.get_level_values("date")]
    day = next(d for prev, d in zip(days, days[1:], strict=False) if bar(store, K.SPY, d) > bar(store, K.SPY, prev, "close") * 1.001)
    prev = days[days.index(day) - 1]
    shares = math.trunc(10_000_000 / bar(store, K.SPY, prev, "close"))      # all of the cash at the last close
    code = (algo(f"        self.market_order(self.spy, {shares})\n").replace("on(2024, 3, 4)", f"on({day.year}, {day.month}, {day.day})")
            .replace("set_cash(100_000)", "set_cash(10_000_000)"))
    r, out = runner(code, prev, day)
    assert r.status == "completed", r.error
    t = rows(out, "trades.csv")
    assert float(t[0]["quantity"]) == math.floor(10_000_000 / bar(store, K.SPY, day)) < shares
    assert "cut from" in out.log() and float(rows(out, "equity.csv")[-1]["cash"]) >= 0


def test_set_holdings_fully_invested_is_never_rejected(runner):
    """set_holdings sizes against 99.75% of the equity at the last close: inside a cash account's cash, with the default costs."""
    code = ("\nclass T(Algorithm):\n    def initialize(self):\n        self.spy = self.add_equity('SPY').symbol\n"
            "        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(9, 0),"
            " lambda: self.set_holdings(self.spy, 1.0 if self.time.day % 2 else 0.5))\n" + EVENTS)
    r, out = runner(code, date(2024, 3, 1), date(2024, 4, 30))
    assert r.status == "completed", r.error
    assert "INVALID" not in out.log() and "insufficient" not in out.log()


MARGIN = "        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)\n"


def test_margin_allows_up_to_its_leverage_and_charges_interest(runner, store):
    price = bar(store, K.SPY, date(2024, 3, 1), "close")
    ok, too_much = math.trunc(180_000 / price), math.trunc(70_000 / price)  # 1.8x fits in 2x; another 0.7x does not
    code = algo(f"        self.market_order(self.spy, {ok})\n        self.market_order(self.spy, {too_much})\n", MARGIN)
    r, out = runner(code, date(2024, 3, 1), date(2024, 3, 8))
    assert r.status == "completed", r.error
    assert [float(x["quantity"]) for x in rows(out, "trades.csv")] == [ok]
    assert "INVALID 0 insufficient buying power" in out.log() and "leverage 2" in out.log()
    eq = rows(out, "equity.csv")
    bm = K.TREASURY_MONTH1[date(2023, 7, 27)]                                                 # the 1-month yield in March 2024
    earned = 100_000 * (bm - CREDIT_SPREAD) * 3 / INTEREST_DAYS                               # Friday's cash over the weekend
    borrowed = 100_000 + earned - ok * bar(store, K.SPY, date(2024, 3, 4))
    assert borrowed < 0 and float(eq[1]["cash"]) == pytest.approx(borrowed)                   # bought at the 03-04 open
    assert float(eq[2]["cash"]) == pytest.approx(borrowed * (1 + (bm + DEBIT_SPREAD) / INTEREST_DAYS))   # one night borrowed
    st = out.run_json()["statistics"]
    assert st["Margin Interest"] != "$0" and int(st["Days With Negative Cash"]) == len(eq) - 1


def test_add_equity_leverage_raises_the_limit_and_shorts_are_allowed_on_margin(runner, store):
    price = bar(store, K.SPY, date(2024, 3, 1), "close")
    shares = math.trunc(250_000 / price)                                    # 2.5x: over the default 2x, inside 3x
    code = algo(f"        self.market_order(self.spy, {shares})\n", MARGIN + '        self.add_equity("SPY", leverage=3)\n')
    r, out = runner(code, date(2024, 3, 1), date(2024, 3, 6))
    assert r.status == "completed", r.error
    assert [float(x["quantity"]) for x in rows(out, "trades.csv")] == [shares]
    r, out = runner(algo("        self.market_order(self.spy, -10)\n", MARGIN), date(2024, 3, 1), date(2024, 3, 6))
    assert [float(x["quantity"]) for x in rows(out, "trades.csv")] == [-10]


def test_leverage_alone_does_not_borrow_in_a_cash_account(runner, store):
    shares = math.trunc(150_000 / bar(store, K.SPY, date(2024, 3, 1), "close"))
    code = algo(f"        self.market_order(self.spy, {shares})\n", '        self.add_equity("SPY", leverage=2)\n')
    _, out = runner(code, date(2024, 3, 1), date(2024, 3, 6))
    assert "leverage counts only in a margin account" in out.log() and "insufficient buying power" in out.log()


def test_other_brokerages_are_not_supported(runner):
    r, _ = runner("\nclass T(Algorithm):\n    def initialize(self):\n        self.set_brokerage_model(7, AccountType.MARGIN)\n",
                  date(2024, 3, 1), date(2024, 3, 6))
    assert r.status == "failed" and "set_brokerage_model" in r.error


def test_a_paper_account_with_negative_cash_goes_on(store, tmp_path, runner):
    """A paper account from before the cash rules, holding SPY on borrowed cash: it does not crash, its buys are rejected and its
    sales go through."""
    code = """
class T(Algorithm):
    def initialize(self):
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.on(2024, 12, 30), self.time_rules.at(9, 0), lambda: self.market_order(self.spy, 5))
        self.schedule.on(self.date_rules.on(2024, 12, 31), self.time_rules.at(9, 0), lambda: self.market_order(self.spy, -50))
""" + EVENTS
    project = runner.project(code, name="borrowed")
    initial = {"cash": -10_000.0, "positions": [{"sid": K.SPY, "quantity": 100, "avg_price": 400.0}]}
    r = run_algorithm(project, store=store, start=date(2024, 12, 30), end=date(2025, 1, 2), run_dir=tmp_path / "run",
                      objects_dir=tmp_path / "objects", run_id="borrowed", paper=True, initial=initial)
    assert r.status == "completed", r.error
    state = json.loads((r.run_dir / "paper.json").read_text())
    assert [f["quantity"] for f in state["fills"]] == [-50]
    log = (r.run_dir / "log.txt").read_text()
    assert "insufficient buying power" in log and "a cash account does not borrow" in log
    assert state["days"][0]["cash"] == pytest.approx(-10_000.0)                 # no interest in a cash account
