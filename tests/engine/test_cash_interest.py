"""Interest on cash (quantlab/engine/brokerage.py, 2026-12-18). Fake data only; the fake 1-month yield is K.TREASURY_MONTH1.

    each close   on the previous close's cash, at the 1-month yield (BM) known at that previous close, x calendar days / 360
                 positive cash (either account)       earns max(BM - CREDIT_SPREAD, 0)      Interest Earned
                 negative cash (margin account)       pays BM + DEBIT_SPREAD                Margin Interest
                 no yield known (no table, too early) pays MARGIN_INTEREST_RATE, earns 0    (as before)

| Case                                                     | Test                                              |
|----------------------------------------------------------|---------------------------------------------------|
| cash earns, worked by hand across a rate change          | test_cash_earns_the_rate_known_the_night_before   |
| borrowed cash pays BM + 1.5% across the same change      | test_borrowed_cash_pays_the_benchmark_plus_spread |
| BM below 0.5%: earns nothing, pays BM + 1.5%             | test_near_zero_rates_earn_nothing                 |
| no yields in the store: 6% paid, nothing earned          | test_without_yields_the_old_rule_holds            |
Every run is also checked day by day by `reconcile` (tests/engine/ledger.py), as are all the account tests.
"""
import math
from datetime import date

import pytest
from ledger import CASH, close, reconcile, rows, stat, strategy

from quantlab.engine.brokerage import CREDIT_SPREAD, DEBIT_SPREAD, INTEREST_DAYS, MARGIN_INTEREST_RATE
from quantlab.testing import cases as K

CUT = date(2024, 9, 19)                          # the fake 1-month yield steps from 5.4% to 4.9% on this day
BEFORE, AFTER = K.TREASURY_MONTH1[date(2023, 7, 27)], K.TREASURY_MONTH1[CUT]


def _cash(out) -> dict[str, float]:
    return {x["day"]: float(x["cash"]) for x in rows(out, "equity.csv")}


def test_cash_earns_the_rate_known_the_night_before(runner, store):
    """A cash account buys 10 SPY and keeps the rest in cash. The night into 09-19 earns the 5.4% known at 09-18's close; the
    night into 09-20 the 4.9% known at 09-19's close: a change is used from the close it is known at, never before."""
    r, out = runner(strategy(store, [(date(2024, 9, 16), K.SPY, 10)], margin=False), date(2024, 9, 13), date(2024, 9, 23))
    assert r.status == "completed", r.error
    c = _cash(out)
    assert c["2024-09-19"] == pytest.approx(c["2024-09-18"] * (1 + (BEFORE - CREDIT_SPREAD) / INTEREST_DAYS))
    assert c["2024-09-20"] == pytest.approx(c["2024-09-19"] * (1 + (AFTER - CREDIT_SPREAD) / INTEREST_DAYS))
    assert c["2024-09-23"] == pytest.approx(c["2024-09-20"] * (1 + (AFTER - CREDIT_SPREAD) * 3 / INTEREST_DAYS))   # a weekend
    got = reconcile(store, out, margin=False)
    assert got["earned"] > 0 and got["interest"] == 0
    assert stat(out, "Interest Earned") == f"${got['earned']:,.0f}" and stat(out, "Margin Interest") is None


def test_borrowed_cash_pays_the_benchmark_plus_spread(runner, store):
    """1.8x SPY on margin from 09-16: negative cash pays 5.4% + 1.5% into 09-19 and 4.9% + 1.5% after."""
    q = math.trunc(180_000 / close(store, K.SPY, date(2024, 9, 13)))
    r, out = runner(strategy(store, [(date(2024, 9, 16), K.SPY, q)]), date(2024, 9, 13), date(2024, 9, 23))
    assert r.status == "completed", r.error
    c = _cash(out)
    assert c["2024-09-18"] < 0
    assert c["2024-09-19"] == pytest.approx(c["2024-09-18"] * (1 + (BEFORE + DEBIT_SPREAD) / INTEREST_DAYS))
    assert c["2024-09-20"] == pytest.approx(c["2024-09-19"] * (1 + (AFTER + DEBIT_SPREAD) / INTEREST_DAYS))
    got = reconcile(store, out)
    assert got["interest"] > 0 and stat(out, "Margin Interest") == f"${got['interest']:,.0f}"


def test_near_zero_rates_earn_nothing(runner, store):
    """In 2021 the fake 1-month yield is 0.05%: cash earns max(0.05% - 0.5%, 0) = 0, and borrowed cash pays 1.55%."""
    day = date(2021, 6, 1)
    r, out = runner(strategy(store, [(day, K.SPY, 10)], margin=False), date(2021, 5, 28), date(2021, 6, 8))
    assert r.status == "completed", r.error
    assert reconcile(store, out, margin=False)["earned"] == 0 and stat(out, "Interest Earned") is None
    q = math.trunc(180_000 / close(store, K.SPY, date(2021, 5, 28)))
    r, out = runner(strategy(store, [(day, K.SPY, q)]), date(2021, 5, 28), date(2021, 6, 8))
    c = _cash(out)
    bm = K.TREASURY_MONTH1[date(2020, 3, 16)]
    assert c["2021-06-03"] == pytest.approx(c["2021-06-02"] * (1 + (bm + DEBIT_SPREAD) / INTEREST_DAYS))
    reconcile(store, out)


def _without_yields(store):
    from quantlab.data.store import Store
    store = Store(store.root)
    txn = store.begin("as before the treasury table")
    txn.write("treasury_daily", store.read("treasury_daily").iloc[0:0], replace_table=True)
    return Store(store.root, txn.commit())


def test_without_yields_the_old_rule_holds(runner, fresh_store):
    """A store whose treasury_daily is empty (data from before 2026-12-18 not updated yet): borrowed cash pays the old flat 6%
    and cash earns nothing, exactly as before."""
    s = _without_yields(fresh_store)
    q = math.trunc(180_000 / close(s, K.SPY, date(2024, 9, 13)))
    r, out = runner(strategy(s, [(date(2024, 9, 16), K.SPY, q)]), date(2024, 9, 13), date(2024, 9, 23), store=s)
    assert r.status == "completed", r.error
    c = _cash(out)
    assert c["2024-09-16"] == pytest.approx(CASH - q * float(rows(out, "trades.csv")[0]["price"]))       # nothing earned
    assert c["2024-09-17"] == pytest.approx(c["2024-09-16"] * (1 + MARGIN_INTEREST_RATE / INTEREST_DAYS))
    assert stat(out, "Interest Earned") is None
    got = reconcile(s, out)
    assert got["earned"] == 0
