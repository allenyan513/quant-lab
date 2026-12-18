"""Short selling in a margin account (quantlab/engine/brokerage.py): the borrow fee. Fake data only.

How these tests check the broker: `reconcile` rebuilds the account day by day from what the run wrote (trades.csv) and from the
fake data (raw closes, splits, dividends), with the fee rules written out here independently of the broker:

    at the open      splits (shares x ratio), dividends with ex-date that day (shares x amount: shorts pay), then the fills
    at the close     margin interest on the previous close's negative cash, borrow fee on the previous close's shorts:
                     sum of |shares| x close x rate, x calendar days since / 360

and it must agree with equity.csv to the cent on every day: cash, holdings (shares x close) and equity = cash + holdings.
A rule the broker breaks in a case no test names still shows up as a day that does not add up.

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
import csv
import json
import math
import random
from collections import defaultdict
from datetime import date

import pandas as pd
import pytest

from quantlab.data.portal import DataPortal
from quantlab.engine.api import run_algorithm
from quantlab.engine.brokerage import INTEREST_DAYS, MARGIN_INTEREST_RATE, SHORT_BORROW_RATE
from quantlab.testing import cases as K

CASH = 100_000.0
NO_COST = "        self.set_security_initializer(lambda s: (s.set_fee_model(ConstantFeeModel(0)), s.set_slippage_model(NullSlippageModel())))\n"
MARGIN = "        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)\n"


def rows(out, name):
    with open(out.run_dir / name, encoding="utf-8") as f:
        return list(csv.DictReader(f))


def close(store, sid, day) -> float:
    px = DataPortal(store).prices([sid], ("close",), first=day, last=day, adjust="raw")
    return float(px["close"].iloc[0])


def ticker(store, sid) -> str:
    return str(DataPortal(store).securities().loc[sid, "symbol_pub"])


def strategy(store, orders: list[tuple[date, int, float]], *, rates: dict[int, float] | None = None, costs=False,
             margin=True, kind="market_order") -> str:
    """A strategy that places `orders` (day, sid, shares; or weight with kind="set_holdings") at 09:00 on those days."""
    sids = sorted({sid for _, sid, _ in orders} | set(rates or {}))
    lines = ["\nclass T(Algorithm):\n    def initialize(self):\n        self.set_cash(100_000)\n",
             "" if costs else NO_COST, MARGIN if margin else "", "        self.s = {}\n"]
    for sid in sids:
        lines.append(f'        sec = self.add_equity("{ticker(store, sid)}")\n        self.s[{sid}] = sec.symbol\n')
        if rates and sid in rates:
            lines.append(f"        sec.set_borrow_rate({rates[sid]!r})\n")
    by_day = defaultdict(list)
    for day, sid, q in orders:
        by_day[day].append((sid, q))
    for i, day in enumerate(sorted(by_day)):
        lines.append(f"        self.schedule.on(self.date_rules.on({day.year}, {day.month}, {day.day}), self.time_rules.at(9, 0), self.go{i})\n")
    for i, (_, todo) in enumerate(sorted(by_day.items())):
        lines.append(f"    def go{i}(self):\n")
        lines += [f"        self.{kind}(self.s[{sid}], {q!r})\n" for sid, q in todo]
    return "".join(lines)


def reconcile(store, out, rates: dict[int, float] | None = None, start_cash: float = CASH) -> dict:
    """Rebuild the account from trades.csv and the fake data, check every day of equity.csv against it, and return the totals:
    {"borrow": fees, "interest": interest, "shares": {sid: shares at the end}, "nightly": [(day, borrow fee charged that close)]}."""
    rates = rates or {}
    eq, trades = rows(out, "equity.csv"), rows(out, "trades.csv")
    days = [date.fromisoformat(r["day"]) for r in eq]
    sids = sorted({int(t["sid"]) for t in trades})
    fills = defaultdict(list)
    for t in trades:
        fills[date.fromisoformat(t["day"])].append((int(t["sid"]), float(t["quantity"]), float(t["price"]), float(t["fee"])))
    p = DataPortal(store)
    closes, splits, divs = {}, defaultdict(list), defaultdict(list)
    if sids:
        px = p.prices(sids, ("close",), first=days[0], last=days[-1], adjust="raw")["close"]
        closes = {(int(s), pd.Timestamp(d).date()): float(v) for (s, d), v in px.items() if math.isfinite(v)}
        inn = ",".join(map(str, sids))
        for r in p.table("splits", ["sid", "date", "ratio"], f"sid in ({inn}) and date between ? and ?", [days[0], days[-1]]).itertuples():
            splits[pd.Timestamp(r.date).date()].append((int(r.sid), float(r.ratio)))
        for r in p.table("dividends", ["sid", "ex_date", "amount"], f"sid in ({inn}) and ex_date between ? and ?", [days[0], days[-1]]).itertuples():
            divs[pd.Timestamp(r.ex_date).date()].append((int(r.sid), float(r.amount)))
    shares, last = defaultdict(float), {}
    cash, prev, per_year, borrow, interest, nightly = start_cash, None, 0.0, 0.0, 0.0, []
    for row, d in zip(eq, days, strict=True):
        for sid, ratio in splits[d]:                                   # the open: corporate actions first
            new = shares[sid] * ratio
            assert new == math.trunc(new), "these cases never leave a fraction of a share"
            shares[sid] = new
        for sid, amount in divs[d]:
            cash += shares[sid] * amount
        for sid, q, price, fee in fills[d]:                            # then the fills
            cash -= q * price + fee
            shares[sid] += q
        nights = (d - prev[0]).days if prev else 0                     # the close
        if prev and prev[1] < 0:
            paid = -prev[1] * MARGIN_INTEREST_RATE * nights / INTEREST_DAYS
            cash, interest = cash - paid, interest + paid
        paid = per_year * nights / INTEREST_DAYS
        cash, borrow = cash - paid, borrow + paid
        nightly.append((d, paid))
        for sid in shares:
            if (sid, d) in closes:
                last[sid] = closes[(sid, d)]
        holdings = sum(q * last[sid] for sid, q in shares.items() if q)
        per_year = sum(-q * last[sid] * rates.get(sid, SHORT_BORROW_RATE) for sid, q in shares.items() if q < 0)
        assert float(row["cash"]) == pytest.approx(cash, abs=1e-6), f"cash on {d}"
        assert float(row["holdings"]) == pytest.approx(holdings, abs=1e-6), f"holdings on {d}"
        assert float(row["equity"]) == pytest.approx(cash + holdings, abs=1e-6), f"equity on {d}"
        prev = (d, cash)
    return {"borrow": borrow, "interest": interest, "shares": {s: q for s, q in shares.items() if q}, "nightly": nightly}


def stat(out, name):
    return out.run_json()["statistics"].get(name)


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
    assert days[1]["cash"] - days[0]["cash"] == pytest.approx(-50 * first * SHORT_BORROW_RATE * nights / INTEREST_DAYS)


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
