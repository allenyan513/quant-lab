"""Maintenance margin and margin calls in a margin account (quantlab/engine/brokerage.py). Fake data only.

Every test checks the run day by day with tests/engine/ledger.py `reconcile` (cash, holdings and equity to the cent); the
margin rules are written out here, independently of the broker:

    maintenance margin   sum over holdings of |shares x close| x rate (long 25%, short 30%, or set_maintenance_margin)
    at each close        equity < maintenance margin: a margin call; equity - maintenance < 5% of equity: a warning only
    a margin call        worst unrealized profit first, as few whole shares as bring the maintenance margin to <= 90% of equity

The fake prices move little, so most tests raise the maintenance rate with set_maintenance_margin to make a call happen on a
chosen day. The cases:

    | situation                                            | test                                                      |
    |------------------------------------------------------|-----------------------------------------------------------|
    | a leveraged long called, shares worked by hand       | test_a_long_below_its_maintenance_margin_is_called        |
    | equal to the maintenance margin / a cent below       | test_equal_is_fine_and_just_below_is_called               |
    | inside 5%: a warning, nothing sold                   | test_a_warning_sells_nothing                              |
    | a short called (buys back)                           | test_a_short_is_called_and_bought_back                    |
    | the defaults: 25% long, 30% short                    | test_the_default_rates_are_25_long_and_30_short           |
    | two holdings: the worst loser first                  | test_the_worst_loser_is_sold_first                        |
    | on_margin_call changes the list / returns nothing    | test_on_margin_call_can_change_the_orders                 |
    | orders waiting that add are canceled, others kept    | test_orders_that_add_are_canceled                         |
    | no open price the next day (a delisting)             | test_a_call_order_with_no_open_price_is_canceled          |
    | equity at or below zero: everything is sold          | test_equity_below_zero_sells_everything                   |
    | a cash account is never called                       | test_a_cash_account_is_never_called                       |
    | paper trading (same broker)                          | test_a_paper_account_is_called_too                        |
    | a bad rate                                           | test_a_bad_maintenance_rate_is_refused                    |
    | a split, dividends, longs and shorts, at random      | test_random_orders_never_end_a_day_below_margin           |

Not modelled (docs/how-it-works/5-engine.md): intraday moves (a call is decided at the close and fills at the next open, so a gap
overnight can make it worse), a broker selling before the open, house margins that change with the market.
"""
import json
import math
import random
import re
from datetime import date

import pandas as pd
import pytest
from ledger import CASH, benchmark, close, reconcile, rows, stat, strategy

from quantlab.data.portal import DataPortal
from quantlab.engine.api import run_algorithm
from quantlab.engine.brokerage import CREDIT_SPREAD, INTEREST_DAYS, MARGIN_CALL_BUFFER, MARGIN_CALL_WARNING
from quantlab.testing import cases as K

MON, TUE = date(2024, 3, 4), date(2024, 3, 5)


def monday_cash(store) -> float:
    """The cash on Monday's open: the $100k start plus Friday-to-Monday interest at the 1-month yield less 0.5%."""
    return CASH * (1 + (benchmark(store)(date(2024, 3, 1)) - CREDIT_SPREAD) * 3 / INTEREST_DAYS)
LOGS = """
    def on_margin_call_warning(self):
        self.log("handler: warning")
"""


def open_(store, sid, day) -> float:
    px = DataPortal(store).prices([sid], ("open",), first=day, last=day, adjust="raw")
    return float(px["open"].iloc[0])


def calls(out) -> list[str]:
    """The days of the margin calls the log reports."""
    return re.findall(r"Margin call on (\d{4}-\d\d-\d\d):", out.log())


def call_fills(out) -> list[tuple[str, int, float]]:
    return [(t["day"], int(t["sid"]), float(t["quantity"])) for t in rows(out, "trades.csv") if t["tag"] == "margin call"]


def expected_call(positions: dict[int, tuple[float, float, float]], rates: dict[int, float], equity: float) -> list[tuple[int, float]]:
    """The rule, written out: positions {sid: (shares, close, unrealized profit)} -> [(sid, signed shares to trade)]."""
    left = sum(abs(q * c) * rates[s] for s, (q, c, _) in positions.items())
    target, out = (1 - MARGIN_CALL_BUFFER) * equity, []
    for s, (q, c, _) in sorted(positions.items(), key=lambda kv: kv[1][2]):
        if left <= target:
            break
        n = min(abs(q), math.ceil((left - target) / (c * rates[s]) - 1e-9))
        left -= n * c * rates[s]
        out.append((s, -math.copysign(n, q)))
    return out


def test_a_long_below_its_maintenance_margin_is_called(runner, store):
    """Buy $190k of SPY on $100k (1.9x, inside 2x) with a 55% maintenance margin: $104.5k needed, about $100k of equity, so the
    first close calls. Shares to sell, by hand: ceil((0.55 x q x C - 0.9 x E) / (0.55 x C)); they go at Tuesday's open."""
    q = math.trunc(190_000 / close(store, K.SPY, date(2024, 3, 1)))
    r, out = runner(strategy(store, [(MON, K.SPY, q)], maintenance={K.SPY: 0.55}), date(2024, 3, 1), date(2024, 3, 8))
    assert r.status == "completed", r.error
    c, o = close(store, K.SPY, MON), open_(store, K.SPY, MON)
    equity = monday_cash(store) - q * o + q * c
    n = math.ceil((0.55 * q * c - 0.9 * equity) / (0.55 * c))
    assert calls(out)[0] == str(MON) and call_fills(out)[0] == (str(TUE), K.SPY, -n)
    got = reconcile(store, out)
    for d, eq, pos in got["closes"]:                     # after the call, every close is back above the maintenance margin
        if d > MON:
            assert eq >= sum(abs(q_ * c_) * 0.55 for q_, c_ in pos.values()) or str(d) in calls(out), d
    assert stat(out, "Margin Calls") == str(len(calls(out)))


def _boundary_rate(store, q):
    c, o = close(store, K.SPY, MON), open_(store, K.SPY, MON)
    return (monday_cash(store) - q * o + q * c) / (q * c)          # the rate at which Monday's maintenance margin equals its equity


def test_equal_is_fine_and_just_below_is_called(runner, store):
    q = 500
    rate = _boundary_rate(store, q)
    r, out = runner(strategy(store, [(MON, K.SPY, q)], maintenance={K.SPY: rate * (1 - 1e-12)}), date(2024, 3, 1), MON)
    assert r.status == "completed", r.error
    assert calls(out) == []                          # at the maintenance margin (to a rounding error): not called
    r, out = runner(strategy(store, [(MON, K.SPY, q)], maintenance={K.SPY: rate * (1 + 1e-6)}), date(2024, 3, 1), MON)
    assert calls(out) == [str(MON)]                  # a hair below: called


def test_a_warning_sells_nothing(runner, store):
    """3% of equity left above the maintenance margin: inside the 5% warning band, so on_margin_call_warning, no order."""
    q = 500
    rate = _boundary_rate(store, q) * (1 - 0.03)
    assert 0.03 < MARGIN_CALL_WARNING
    r, out = runner(strategy(store, [(MON, K.SPY, q)], maintenance={K.SPY: rate}, extra=LOGS), date(2024, 3, 1), MON)
    assert r.status == "completed", r.error
    assert "handler: warning" in out.log() and "Margin call warning" in out.log() and calls(out) == []
    assert call_fills(out) == [] and stat(out, "Margin Calls") is None


def test_a_short_is_called_and_bought_back(runner, store):
    """Short $150k of SPY on $100k. At the default short rate (30%) that needs $45k: fine. At 70% it needs $105k: called,
    and the call buys shares back."""
    q = -math.trunc(150_000 / close(store, K.SPY, date(2024, 3, 1)))
    r, out = runner(strategy(store, [(MON, K.SPY, q)]), date(2024, 3, 1), date(2024, 3, 8))
    assert r.status == "completed", r.error
    assert calls(out) == []
    got = reconcile(store, out)
    _, eq, pos = got["closes"][1]
    assert eq > sum(abs(q_ * c_) * 0.30 for q_, c_ in pos.values())
    r, out = runner(strategy(store, [(MON, K.SPY, q)], maintenance={K.SPY: 0.70}), date(2024, 3, 1), date(2024, 3, 8))
    c, o = close(store, K.SPY, MON), open_(store, K.SPY, MON)
    want = expected_call({K.SPY: (q, c, q * (c - o))}, {K.SPY: 0.70}, monday_cash(store) - q * o + q * c)
    assert calls(out)[0] == str(MON) and call_fills(out)[0] == (str(TUE), K.SPY, want[0][1]) and want[0][1] > 0
    reconcile(store, out)


def test_the_default_rates_are_25_long_and_30_short(runner, store):
    """At 5x leverage, holdings of 3.6x equity need 0.25 x 3.6 = 0.90x equity long (not called, and 10% left is no warning)
    and 0.30 x 3.6 = 1.08x equity short (called)."""
    q = math.trunc(360_000 / close(store, K.SPY, date(2024, 3, 1)))
    r, out = runner(strategy(store, [(MON, K.SPY, q)], leverage={K.SPY: 5}), date(2024, 3, 1), MON)
    assert r.status == "completed", r.error
    assert calls(out) == [] and "Margin call warning" not in out.log()
    r, out = runner(strategy(store, [(MON, K.SPY, -q)], leverage={K.SPY: 5}), date(2024, 3, 1), MON)
    assert r.status == "completed", r.error
    assert calls(out) == [str(MON)]


def test_the_worst_loser_is_sold_first(runner, store):
    """Two longs of about $95k each on $100k, at a 100% maintenance rate: $190k needed, about $100k of equity, so the call must
    shed $100k of requirement, more than either holding. The one with the worse unrealized profit at Monday's close goes
    first, all of it, then as much of the other as still needed."""
    a, b = K.SPY, K.DIVIDEND_PAYER
    qa, qb = (math.trunc(95_000 / close(store, s, date(2024, 3, 1))) for s in (a, b))
    rates = {a: 1.0, b: 1.0}
    r, out = runner(strategy(store, [(MON, a, qa), (MON, b, qb)], maintenance=rates), date(2024, 3, 1), date(2024, 3, 6))
    assert r.status == "completed", r.error
    pos = {s: (q, close(store, s, MON), q * (close(store, s, MON) - open_(store, s, MON))) for s, q in ((a, qa), (b, qb))}
    equity = monday_cash(store) + sum(q * (c - open_(store, s, MON)) for s, (q, c, _) in pos.items())
    want = expected_call(pos, rates, equity)
    assert len(want) == 2, "the case must need both holdings"
    assert [(s, q) for _, s, q in call_fills(out)] == want
    reconcile(store, out)


def test_on_margin_call_can_change_the_orders(runner, store):
    """A strategy that sells twice what the call asks, and one that returns nothing: the first sells more, the second sells
    nothing and is called again at the next close."""
    q = math.trunc(190_000 / close(store, K.SPY, date(2024, 3, 1)))
    more = """
    def on_margin_call(self, requests):
        return [SubmitOrderRequest(r.symbol, 2 * r.quantity, "my margin call") for r in requests]
"""
    r, out = runner(strategy(store, [(MON, K.SPY, q)], maintenance={K.SPY: 0.55}), date(2024, 3, 1), TUE)
    base = call_fills(out)[0][2]
    r, out = runner(strategy(store, [(MON, K.SPY, q)], maintenance={K.SPY: 0.55}, extra=more), date(2024, 3, 1), TUE)
    assert r.status == "completed", r.error
    t = [x for x in rows(out, "trades.csv") if x["tag"] == "my margin call"]
    assert [float(x["quantity"]) for x in t] == [2 * base]
    nothing = """
    def on_margin_call(self, requests):
        return []
"""
    r, out = runner(strategy(store, [(MON, K.SPY, q)], maintenance={K.SPY: 0.55}, extra=nothing), date(2024, 3, 1), date(2024, 3, 6))
    assert r.status == "completed", r.error
    assert call_fills(out) == [] and calls(out)[:2] == [str(MON), str(TUE)]


def test_orders_that_add_are_canceled(runner, store):
    """At 15:00 on Monday the strategy orders 10 more SPY and sells 5 DIVIDEND_PAYER (both would fill Tuesday). The call at
    Monday's close cancels the buy (it adds) and keeps the sale."""
    q = math.trunc(150_000 / close(store, K.SPY, date(2024, 3, 1)))
    init = "        self.schedule.on(self.date_rules.on(2024, 3, 4), self.time_rules.at(15, 0), self.late)\n"
    extra = f"""
    def late(self):
        self.market_order(self.s[{K.SPY}], 10)
        self.market_order(self.s[{K.DIVIDEND_PAYER}], -5)
    def on_order_event(self, e):
        self.log(f"event {{e.symbol.value}} {{e.status.name}} {{e.message}}")
"""
    code = strategy(store, [(MON, K.SPY, q), (MON, K.DIVIDEND_PAYER, 100)], maintenance={K.SPY: 0.7, K.DIVIDEND_PAYER: 0.7},
                    init=init, extra=extra)
    r, out = runner(code, date(2024, 3, 1), TUE)
    assert r.status == "completed", r.error
    log = out.log()
    assert calls(out) == [str(MON)]
    assert "SPY CANCELED margin call: an order that adds to a position is canceled" in log
    tue = [(int(t["sid"]), float(t["quantity"]), t["tag"]) for t in rows(out, "trades.csv") if t["day"] == str(TUE)]
    assert (K.DIVIDEND_PAYER, -5.0, "") in tue and not any(s == K.SPY and q_ > 0 for s, q_, _ in tue)
    reconcile(store, out)


def test_a_call_order_with_no_open_price_is_canceled(runner, store):
    """Called at the close of a stock's last trading day (2023-06-30): there is no open on 07-03, so the call's order is
    canceled; the delisting closes the holding out that day as usual."""
    sid = K.DELISTED
    q = math.trunc(160_000 / close(store, sid, date(2023, 6, 29)))       # 1.6x at a 95% maintenance rate: called that close
    r, out = runner(strategy(store, [(date(2023, 6, 30), sid, q)], maintenance={sid: 0.95}), date(2023, 6, 29), date(2023, 7, 6))
    assert r.status == "completed", r.error
    assert str(K.DELIST_DATE) in calls(out)
    assert "no open price on 2023-07-03" in out.log()
    assert rows(out, "trades.csv")[-1]["tag"] == "delisting liquidation"
    reconcile(store, out)


def test_equity_below_zero_sells_everything(runner, store):
    """40x leverage on a stock that falls 4.8% from the open of 2024-01-11 to its close: the account is under water at that
    close, so the call sells the whole holding at the next open."""
    sid, day = K.DIVIDEND_PAYER, date(2024, 1, 11)
    q = math.trunc(39 * CASH / close(store, sid, date(2024, 1, 10)))
    r, out = runner(strategy(store, [(day, sid, q)], leverage={sid: 40}), date(2024, 1, 10), date(2024, 1, 16))
    assert r.status == "completed", r.error
    got = reconcile(store, out)
    assert dict((d, eq) for d, eq, _ in got["closes"])[day] < 0
    assert call_fills(out)[0] == ("2024-01-12", sid, -float(q)) and got["shares"] == {}


def test_a_cash_account_is_never_called(runner, store):
    q = math.trunc(99_000 / close(store, K.SPY, date(2024, 3, 1)))
    r, out = runner(strategy(store, [(MON, K.SPY, q)], margin=False, maintenance={K.SPY: 0.99}), date(2024, 3, 1), date(2024, 3, 8))
    assert r.status == "completed", r.error
    assert calls(out) == [] and "Margin call warning" not in out.log()


def test_a_paper_account_is_called_too(store, tmp_path, runner):
    """A paper segment that starts with a leveraged SPY holding and a 60% maintenance margin: called at its first close."""
    code = ("\nclass T(Algorithm):\n    def initialize(self):\n"
            "        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)\n"
            '        self.add_equity("SPY").set_maintenance_margin(0.6)\n')
    project = runner.project(code, name="called_paper")
    initial = {"cash": -100_000.0, "positions": [{"sid": K.SPY, "quantity": 500, "avg_price": 500.0}]}
    r = run_algorithm(project, store=store, start=date(2024, 12, 30), end=date(2025, 1, 3), run_dir=tmp_path / "run",
                      objects_dir=tmp_path / "objects", run_id="called_paper", paper=True, initial=initial)
    assert r.status == "completed", r.error
    state = json.loads((r.run_dir / "paper.json").read_text())
    assert any(f["tag"] == "margin call" and f["quantity"] < 0 for f in state["fills"])


@pytest.mark.parametrize("rate", [0, -0.1, 1.5, None])
def test_a_bad_maintenance_rate_is_refused(runner, store, rate):
    r, _ = runner(strategy(store, [(MON, K.SPY, 1)], maintenance={K.SPY: rate}), date(2024, 3, 1), MON)
    assert r.status == "failed" and "maintenance margin must be above 0" in r.error


def test_random_orders_never_end_a_day_below_margin(runner, store):
    """Random longs, shorts, adds, covers and flips with maintenance rates above the 50% that orders are checked against (2x),
    so a holding near the limit is called, across a split and
    dividends: every day reconciles, and every close is either at or above its maintenance margin or has a margin call that
    day. The runs must reach a call, a partial and a full sale, a short bought back and a warning, or the test fails."""
    window = (date(2022, 5, 2), date(2022, 7, 29))
    sids, rates = [K.SPY, K.SPLIT_4_FOR_1, K.DIVIDEND_PAYER], {K.SPY: 0.6, K.SPLIT_4_FOR_1: 0.65, K.DIVIDEND_PAYER: 0.55}
    days = DataPortal(store).sessions(*window)
    px = DataPortal(store).prices(sids, ("close",), first=window[0], last=window[1], adjust="raw")["close"]
    seen = set()
    for seed in range(6):
        rng = random.Random(seed)
        orders = []
        for prev, d in zip(days, days[1:], strict=False):
            if rng.random() < 0.35:
                sid = rng.choice(sids)
                orders.append((d, sid, float(rng.choice([-1, 1]) * max(1, round(rng.uniform(10_000, 80_000) / px[(sid, pd.Timestamp(prev))])))))
        r, out = runner(strategy(store, orders, maintenance=rates, costs=True, extra=LOGS), *window)
        assert r.status == "completed", r.error
        got, called = reconcile(store, out), set(calls(out))
        for d, eq, pos in got["closes"]:
            need = sum(abs(q * c) * rates[s] for s, (q, c) in pos.items())
            assert eq >= need - 1e-6 or str(d) in called, f"seed {seed}: {d} ended below its maintenance margin with no call"
        held, split_done = {}, False
        for t in rows(out, "trades.csv"):
            s, q = int(t["sid"]), float(t["quantity"])
            if not split_done and t["day"] >= str(K.SPLIT_DATE):
                held[K.SPLIT_4_FOR_1], split_done = held.get(K.SPLIT_4_FOR_1, 0) * 4, True
            if t["tag"] == "margin call":
                seen.add("call")
                seen.add("full sale" if abs(held.get(s, 0) + q) < 1e-9 else "partial sale")
                seen |= {"short bought back"} if held.get(s, 0) < 0 else set()
            held[s] = held.get(s, 0) + q
        seen |= {"warning"} if "handler: warning" in out.log() else set()
    assert seen == {"call", "full sale", "partial sale", "short bought back", "warning"}, f"the random runs no longer reach: {seen}"


def test_a_short_under_water_is_bought_back_in_full(runner, store):
    """Short 39x equity of DIVIDEND_PAYER at the open of 2024-10-08 (leverage 40); it rises 6.0% by the close, so the account
    is under water and over its leverage. The call buys back every share at the next open: covering a whole short reduces the
    position, so it is allowed even then (it was refused as "insufficient buying power" until 2026-12-18)."""
    sid, day = K.DIVIDEND_PAYER, date(2024, 10, 8)
    q = -math.trunc(39 * CASH / close(store, sid, date(2024, 10, 7)))
    r, out = runner(strategy(store, [(day, sid, q)], leverage={sid: 40}), date(2024, 10, 7), date(2024, 10, 11))
    assert r.status == "completed", r.error
    got = reconcile(store, out)
    assert dict((d, eq) for d, eq, _ in got["closes"])[day] < 0
    assert call_fills(out)[0] == ("2024-10-09", sid, -float(q)) and got["shares"] == {}
    assert "insufficient buying power" not in out.log()
