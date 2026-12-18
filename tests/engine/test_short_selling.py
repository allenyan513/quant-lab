"""Short selling in a margin account (quantlab/engine/brokerage.py): the borrow fee. Fake data only.

Every test checks the run day by day with tests/engine/ledger.py `reconcile` (cash, holdings and equity to the cent).

The cases (rows: what happens; each named test covers the cells marked):

    | situation                               | test                                                              |
    |-----------------------------------------|-------------------------------------------------------------------|
    | one night, worked by hand               | test_a_short_pays_the_fee_each_night_worked_by_hand              |
    | a weekend (3 nights), a holiday         | test_a_short_pays_the_fee_each_night_worked_by_hand (Fri -> Mon)  |
    | per-stock rate, rate 0                  | test_set_borrow_rate_per_stock / test_a_zero_rate_pays_nothing   |
    | add to a short, cover, flip to long     | test_covering_stops_the_fee_and_a_long_pays_none                  |
    | long only, margin account               | test_covering_stops_the_fee_and_a_long_pays_none (after the flip) |
    | cash account (no short at all)          | test_account.py: test_a_cash_account_cannot_short                |
    | set_holdings(-x)                        | test_set_holdings_and_a_down_insight_short_and_pay                |
    | framework DOWN insight                  | test_set_holdings_and_a_down_insight_short_and_pay                |
    | split (4-for-1) while short             | test_a_split_while_short                                          |
    | dividend while short (the short pays)   | test_a_dividend_while_short                                       |
    | delisting while short                   | test_a_delisting_while_short                                      |
    | the night after the last day            | test_a_short_pays_the_fee_each_night_worked_by_hand (not charged) |
    | paper trading (same broker, a segment)  | test_a_paper_account_short_pays_from_its_first_night              |
    | a bad rate                              | test_a_negative_rate_is_refused                                   |
    | everything mixed, at random             | test_random_orders_always_reconcile                               |

Not modelled (docs/how-it-works/5-engine.md): intraday moves, recalls of borrowed shares, a rate that changes over time by itself.
"""

import json
import math
import random
from datetime import date

import pandas as pd
import pytest
from ledger import MARGIN, NO_COST, benchmark, close, reconcile, rows, stat, strategy

from quantlab.data.portal import DataPortal
from quantlab.engine.api import run_algorithm
from quantlab.engine.brokerage import CREDIT_SPREAD, INTEREST_DAYS, SHORT_BORROW_RATE
from quantlab.testing import cases as K


def test_a_short_pays_the_fee_each_night_worked_by_hand(runner, store):
    """Short 100 SPY at the open of Monday 2024-03-04, held to Tuesday 03-12. The fee at each close is the previous close's
    100 x close x 0.5% / 360 per calendar day: one night Mon -> Tue, three over the weekend Fri 03-08 -> Mon 03-11.
    The night after the last day is never charged."""
    r, out = runner(strategy(store, [(date(2024, 3, 4), K.SPY, -100)]), date(2024, 3, 1), date(2024, 3, 12))
    assert r.status == "completed", r.error
    got = dict(reconcile(store, out)["nightly"])
    mon, fri = close(store, K.SPY, date(2024, 3, 4)), close(store, K.SPY, date(2024, 3, 8))
    assert got[date(2024, 3, 4)] == 0                                              # opened this morning: nothing borrowed overnight yet
    assert got[date(2024, 3, 5)] == pytest.approx(100 * mon * 0.005 * 1 / 360)     # e.g. 100 x $500 x 0.5% / 360 = $0.69
    assert got[date(2024, 3, 11)] == pytest.approx(100 * fri * 0.005 * 3 / 360)    # the weekend counts three nights
    total = sum(got.values())
    assert stat(out, "Borrow Fees") == f"${total:,.0f}" and "pay a borrow fee" in out.log()


def test_set_borrow_rate_per_stock(runner, store):
    """A hard-to-borrow stock at 30% a year next to SPY at the default: each pays its own rate."""
    rates = {K.DIVIDEND_PAYER: 0.30}
    orders = [(date(2024, 3, 4), K.SPY, -50), (date(2024, 3, 4), K.DIVIDEND_PAYER, -200)]
    r, out = runner(strategy(store, orders, rates=rates), date(2024, 3, 1), date(2024, 3, 12))
    assert r.status == "completed", r.error
    assert reconcile(store, out, rates)["borrow"] > 0
    with pytest.raises(AssertionError, match="cash on"):             # the same run does not add up at the default rate
        reconcile(store, out)


def test_a_zero_rate_pays_nothing(runner, store):
    r, out = runner(strategy(store, [(date(2024, 3, 4), K.SPY, -100)], rates={K.SPY: 0.0}), date(2024, 3, 1), date(2024, 3, 12))
    assert r.status == "completed", r.error
    assert reconcile(store, out, {K.SPY: 0.0})["borrow"] == 0
    assert stat(out, "Borrow Fees") is None and "pay a borrow fee" not in out.log()


def test_covering_stops_the_fee_and_a_long_pays_none(runner, store):
    """Short 100 on Monday, add 50 on Tuesday, buy 250 on Thursday (cover the 150 and go 100 long): fees for the nights
    Mon -> Tue (100 shares), Tue -> Wed and Wed -> Thu (150 shares), none from Thursday's close on."""
    orders = [(date(2024, 3, 4), K.SPY, -100), (date(2024, 3, 5), K.SPY, -50), (date(2024, 3, 7), K.SPY, 250)]
    r, out = runner(strategy(store, orders), date(2024, 3, 1), date(2024, 3, 15))
    assert r.status == "completed", r.error
    got = reconcile(store, out)
    c = {d: close(store, K.SPY, date(2024, 3, d)) for d in (4, 5, 6)}
    assert got["borrow"] == pytest.approx((100 * c[4] + 150 * c[5] + 150 * c[6]) * 0.005 / 360)
    assert all(fee == 0 for d, fee in got["nightly"] if d > date(2024, 3, 7)) and got["shares"] == {K.SPY: 100}


def test_set_holdings_and_a_down_insight_short_and_pay(runner, store):
    """The two other ways a strategy goes short pay the same fee: set_holdings(-0.5) and the framework's DOWN insight."""
    r, out = runner(strategy(store, [(date(2024, 3, 4), K.SPY, -0.5)], kind="set_holdings"), date(2024, 3, 1), date(2024, 3, 12))
    assert r.status == "completed", r.error
    got = reconcile(store, out)
    assert got["shares"][K.SPY] < 0 and got["borrow"] > 0
    code = """
class Once(AlphaModel):
    def __init__(self):
        self.done = False
    def update(self, algorithm, data):
        if self.done:
            return []
        self.done = True
        return [Insight.price(algorithm.symbol("SPY"), timedelta(days=30), InsightDirection.DOWN)]

class T(Algorithm):
    def initialize(self):
""" + NO_COST + MARGIN + """        self.add_equity("SPY")
        self.set_alpha(Once())
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 15))
    assert r.status == "completed", r.error
    got = reconcile(store, out)
    assert got["shares"][K.SPY] < 0 and got["borrow"] > 0 and stat(out, "Borrow Fees")


def test_a_split_while_short(runner, store):
    """Short 10 before the 2022-06-01 4-for-1 split: 40 shares after it, at a quarter of the price, so the fee carries on unchanged."""
    sid = K.SPLIT_4_FOR_1
    r, out = runner(strategy(store, [(date(2022, 5, 26), sid, -10)]), date(2022, 5, 25), date(2022, 6, 7))
    assert r.status == "completed", r.error
    got = reconcile(store, out)
    assert got["shares"] == {sid: -40}
    nightly = dict(got["nightly"])                                   # one night each: 10 shares before the split, 40 after
    before, after = nightly[date(2022, 6, 1)], nightly[date(2022, 6, 2)]
    assert after == pytest.approx(before, rel=0.2)                    # the value borrowed did not jump 4x


def test_a_dividend_while_short(runner, store):
    """A short across an ex-date pays the dividend (shares x amount) and the borrow fee, each on its own."""
    sid, ex = K.DIVIDEND_PAYER, date(2023, 3, 15)
    r, out = runner(strategy(store, [(date(2023, 3, 13), sid, -300)]), date(2023, 3, 10), date(2023, 3, 20))
    assert r.status == "completed", r.error
    got = reconcile(store, out)                                       # reconcile charges the dividend to the short on the ex-date
    assert got["borrow"] > 0 and stat(out, "Dividends").startswith("$-")
    assert ex in dict(got["nightly"])


def test_a_delisting_while_short(runner, store):
    """Short a stock whose last trading day is 2023-06-30: closed out on 07-03 at the last close; the weekend before it is
    charged (the shares were borrowed), nothing after."""
    sid = K.DELISTED
    r, out = runner(strategy(store, [(date(2023, 6, 26), sid, -100)]), date(2023, 6, 23), date(2023, 7, 10))
    assert r.status == "completed", r.error
    got = reconcile(store, out)
    assert rows(out, "trades.csv")[-1]["tag"] == "delisting liquidation" and got["shares"] == {}
    nightly = dict(got["nightly"])
    assert nightly[date(2023, 7, 3)] == pytest.approx(100 * close(store, sid, K.DELIST_DATE) * 0.005 * 3 / 360)
    assert all(fee == 0 for d, fee in nightly.items() if d > date(2023, 7, 3))


def test_a_paper_account_short_pays_from_its_first_night(store, tmp_path, runner):
    """A paper segment that starts holding a short (seeded from the previous segment) pays from its first full night on."""
    code = "\nclass T(Algorithm):\n    def initialize(self):\n" + MARGIN + '        self.add_equity("SPY")\n'
    project = runner.project(code, name="short_paper")
    initial = {"cash": 150_000.0, "positions": [{"sid": K.SPY, "quantity": -50, "avg_price": 500.0}]}
    r = run_algorithm(project, store=store, start=date(2024, 12, 30), end=date(2025, 1, 2), run_dir=tmp_path / "run",
                      objects_dir=tmp_path / "objects", run_id="short_paper", paper=True, initial=initial)
    assert r.status == "completed", r.error
    days = json.loads((r.run_dir / "paper.json").read_text())["days"]
    first = close(store, K.SPY, date.fromisoformat(days[0]["day"]))
    nights = (date.fromisoformat(days[1]["day"]) - date.fromisoformat(days[0]["day"])).days
    earned = days[0]["cash"] * (benchmark(store)(date.fromisoformat(days[0]["day"])) - CREDIT_SPREAD) * nights / INTEREST_DAYS
    assert days[1]["cash"] - days[0]["cash"] == pytest.approx(-50 * first * SHORT_BORROW_RATE * nights / INTEREST_DAYS + earned)


def test_a_negative_rate_is_refused(runner, store):
    r, _ = runner(strategy(store, [(date(2024, 3, 4), K.SPY, -1)], rates={K.SPY: -0.01}), date(2024, 3, 1), date(2024, 3, 6))
    assert r.status == "failed" and "borrow rate must be 0 or more" in r.error


WINDOWS = [((date(2022, 5, 2), date(2022, 7, 29)), [K.SPLIT_4_FOR_1, K.DIVIDEND_PAYER]),     # a split, dividends
           ((date(2023, 5, 15), date(2023, 7, 31)), [K.SPY, K.DELISTED, K.DIVIDEND_PAYER])]       # a delisting, dividends
SEEDS = range(8)


def _random_orders(seed: int, sids: list[int], first: date, last: date, store) -> list[tuple[date, int, float]]:
    """On ~40% of the days, buy or sell $5k-$90k of a random stock: big enough to reach the 2x limit (rejections) and to
    borrow cash (interest), with shorts opened, added to, covered and flipped."""
    days = DataPortal(store).sessions(first, last)
    px = DataPortal(store).prices(sids, ("close",), first=first, last=last, adjust="raw")["close"]
    rng = random.Random(seed)
    out = []
    for prev, d in zip(days, days[1:], strict=False):
        if rng.random() < 0.4:
            sid = rng.choice(sids)
            price = px.get((sid, pd.Timestamp(prev)))
            if price is not None and math.isfinite(price):
                out.append((d, sid, float(rng.choice([-1, 1]) * max(1, round(rng.uniform(5_000, 90_000) / price)))))
    return out


def _holding(trades):
    """held(sid, day): shares of sid before the fills of `day` (splits aside)."""
    def held(sid, day):
        return sum(float(t["quantity"]) for t in trades if int(t["sid"]) == sid and t["day"] < day)
    return held


def test_random_orders_always_reconcile(runner, store):
    """Random longs, shorts, adds, covers and flips across a split, dividends and a delisting, with default costs, a per-stock
    rate, orders rejected at the 2x limit and borrowed cash: every day of every run must add up (see reconcile). The test
    also checks the random runs really reached each of those situations, so it cannot quietly test less."""
    rates, seen = {K.DIVIDEND_PAYER: 0.12}, set()
    for seed in SEEDS:
        (first, last), sids = WINDOWS[seed % 2]
        r, out = runner(strategy(store, _random_orders(seed, sids, first, last, store), rates=rates, costs=True), first, last)
        assert r.status == "completed", r.error
        got = reconcile(store, out, rates)
        assert stat(out, "Borrow Fees") == (f"${got['borrow']:,.0f}" if got["borrow"] else None), f"seed {seed}"
        trades, log = rows(out, "trades.csv"), out.log()
        held = _holding(trades)
        seen |= {name for name, hit in [
            ("borrow fee", got["borrow"] > 0), ("interest", got["interest"] > 0), ("rejected", "insufficient buying power" in log),
            ("short across a split", held(K.SPLIT_4_FOR_1, str(K.SPLIT_DATE)) < 0),
            ("short across a delisting", held(K.DELISTED, "2023-07-01") < 0),
            ("short across an ex-date", any(held(K.DIVIDEND_PAYER, ex) < 0 for ex in ("2022-06-15", "2023-06-15"))),
            ("flip", any(held(t_sid, d) * (held(t_sid, d) + q) < 0 for t_sid, d, q in
                         ((int(t["sid"]), t["day"], float(t["quantity"])) for t in trades)))] if hit}
    assert seen == {"borrow fee", "interest", "rejected", "short across a split", "short across a delisting",
                    "short across an ex-date", "flip"}, f"the random runs no longer reach: {seen}"


def _bad_dividend(store, sid, ex: date, amount: float):
    """A copy of the fake store where `sid`'s dividend on `ex` is `amount` a share."""
    from quantlab.data.store import Store
    store = Store(store.root)                         # the latest version: each call edits the copy again
    d = store.read("dividends")
    d.loc[(d["sid"] == sid) & (d["ex_date"].dt.date == ex), "amount"] = amount
    txn = store.begin("test edit")
    txn.write("dividends", d)
    return Store(store.root, txn.commit())


@pytest.mark.parametrize("shares", [100, -100])
def test_a_dividend_above_the_last_close_is_not_paid(runner, fresh_store, store, shares):
    """DIVIDEND_PAYER's 2024-03-15 dividend set to its last close (the guard's edge) and to 1000: neither is paid by a long
    or charged to a short, and the log says so (cash moves as with no dividend; a short still pays its borrow fee). Just below
    the last close it is paid."""
    sid, ex = K.DIVIDEND_PAYER, date(2024, 3, 15)
    last = close(store, sid, date(2024, 3, 14))
    code = strategy(store, [(date(2024, 3, 13), sid, shares)])
    cash = {}
    for amount in (0.0, last, 1000.0, last * 0.999):
        r, out = runner(code, date(2024, 3, 12), date(2024, 3, 18), store=_bad_dividend(fresh_store, sid, ex, amount))
        assert r.status == "completed", r.error
        eq = {x["day"]: float(x["cash"]) for x in rows(out, "equity.csv")}
        cash[amount] = eq["2024-03-15"] - eq["2024-03-14"]
        assert ("not paid" in out.log()) == (amount >= last)
    assert cash[last] == pytest.approx(cash[0.0], abs=1e-6) and cash[1000.0] == pytest.approx(cash[0.0], abs=1e-6)
    assert cash[last * 0.999] - cash[0.0] == pytest.approx(shares * last * 0.999)
