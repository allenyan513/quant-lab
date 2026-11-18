"""Steps 4 and 5 of a strategy (risk rules, execution) on the made-up market
of test_engine.py: the rules by hand, then the same rule in every path that
trades - both engines, the shadow ledger, IBKR paper."""

import numpy as np
import pandas as pd
import pytest

from qf.live import daily, paper
from qf.live.ledger import Ledger
from qf.sim.costs import NoCosts, SizeTier
from qf.sim.engine import simulate
from qf.sim.fast import simulate_fast
from qf.strategy import Schedule, Strategy
from qf.strategy.execution import Execution
from qf.strategy.risk import MaxSectorExposure, MaxWeight
from strategies.sue_large_caps import SueLargeCaps
from test_daily import FakeBroker, Hold, at, close_of, sessions
from test_daily import market as ib_market
from test_engine import DAYS, world
from test_fast import same
from test_paper import Pick
from test_paper import market as paper_market

JAN31 = pd.Timestamp("2024-01-31")


def sectors(tmp_path, by_sid=None):
    """The toy world with A and B in Tech, C in Energy (or `by_sid`)."""
    d = world(tmp_path)
    m = d.table("monthly").copy()
    m["sector"] = m["sid"].map(by_sid or {"A": "Tech", "B": "Tech", "C": "Energy"})
    return d.replace(monthly=m)


class Weights(Strategy):
    """A fixed target through create_targets(), so decide() runs the risk rules."""
    name = "weights"
    schedule = Schedule.month_end()
    params = {"weights": {}}

    def select(self, ctx):
        return pd.Index(list(self.params["weights"]))

    def update(self, ctx, sids):
        return pd.Series(1.0, index=sids)

    def create_targets(self, ctx, scores):
        return pd.Series(self.params["weights"], dtype=float)


# ---------------------------------------------------------------------------
# step 4: risk rules
# ---------------------------------------------------------------------------
def test_max_weight_cuts_each_side_to_the_cap_and_leaves_the_rest_in_cash():
    got = MaxWeight(0.25).manage_risk(None, pd.Series({"A": 0.5, "B": 0.25, "C": 0.125, "D": -0.5}))
    assert got.to_dict() == {"A": 0.25, "B": 0.25, "C": 0.125, "D": -0.25}     # B exactly on the cap: kept


def test_max_sector_exposure_scales_a_sector_down_gross_and_skips_names_without_one(tmp_path):
    from qf.data.context import Context
    ctx = Context(sectors(tmp_path), JAN31)
    # Tech = A + B = 0.75 > 0.5: both x 2/3; Energy (C) 0.25 under the cap
    got = MaxSectorExposure(0.5).manage_risk(ctx, pd.Series({"A": 0.375, "B": 0.375, "C": 0.25}))
    assert got.to_dict() == pytest.approx({"A": 0.25, "B": 0.25, "C": 0.25})
    # gross, not net: long 0.375 + short 0.375 = 0.75 in Tech
    got = MaxSectorExposure(0.5).manage_risk(ctx, pd.Series({"A": 0.375, "B": -0.375}))
    assert got.to_dict() == pytest.approx({"A": 0.25, "B": -0.25})
    # exactly on the cap: untouched
    got = MaxSectorExposure(0.5).manage_risk(ctx, pd.Series({"A": 0.25, "B": 0.25}))
    assert got.to_dict() == {"A": 0.25, "B": 0.25}
    # C has no sector: in no group, never cut
    ctx = Context(sectors(tmp_path, {"A": "Tech", "B": "Tech", "C": None}), JAN31)
    got = MaxSectorExposure(0.5).manage_risk(ctx, pd.Series({"A": 0.25, "C": 0.75}))
    assert got.to_dict() == {"A": 0.25, "C": 0.75}


@pytest.mark.parametrize("rule", [MaxWeight, MaxSectorExposure])
@pytest.mark.parametrize("cap", [0.0, 1.5])
def test_a_cap_outside_0_1_is_refused(rule, cap):
    with pytest.raises(ValueError, match="share of NAV"):
        rule(cap)


def test_decide_runs_the_rules_in_order_and_keep_holdings_skips_them(tmp_path):
    from qf.data.context import Context
    ctx = Context(sectors(tmp_path), JAN31)

    class Both(Weights):
        risk = (MaxSectorExposure(0.5), MaxWeight(0.2))

    class Swapped(Weights):
        risk = (MaxWeight(0.2), MaxSectorExposure(0.5))

    w = {"A": 0.5, "B": 0.25, "C": 0.25}
    # sector first: Tech 0.75 -> A 1/3, B 1/6; then the 0.2 cap: A 0.2
    assert Both(weights=w).decide(ctx).to_dict() == pytest.approx({"A": 0.2, "B": 1 / 6, "C": 0.2})
    # cap first: A 0.2, B 0.2, C 0.2; Tech 0.4 is under 0.5
    assert Swapped(weights=w).decide(ctx).to_dict() == pytest.approx({"A": 0.2, "B": 0.2, "C": 0.2})

    class Keep(Both):
        def create_targets(self, ctx, scores):
            return None
    assert Keep(weights=w).decide(ctx) is None


def test_the_backtest_holds_the_cut_target_and_the_cut_as_cash(tmp_path):
    class Capped(Weights):
        risk = (MaxSectorExposure(0.5),)
    res = simulate(Capped(weights={"A": 1 / 3, "B": 1 / 3, "C": 1 / 3}), sectors(tmp_path), "2024-01-01",
                   "2024-01-31", costs=NoCosts(), fill="same_close")
    # Tech 2/3 -> 0.5: A and B 0.25 each; C 1/3; cash 1 - 0.5 - 1/3 = 1/6
    assert res.targets[JAN31].to_dict() == pytest.approx({"A": 0.25, "B": 0.25, "C": 1 / 3})
    assert res.daily.loc[JAN31, "cash"] == pytest.approx(1 / 6)


# ---------------------------------------------------------------------------
# step 5: execution
# ---------------------------------------------------------------------------
def test_min_trade_leaves_small_changes_undone_but_always_sells_to_zero():
    ex = Execution(min_trade=0.25)
    current = pd.Series({"A": 0.5, "B": 0.25, "C": 0.125})
    target = pd.Series({"A": 0.75, "B": 0.375, "C": 0.0, "D": 0.125, "E": 0.5})
    # A: +0.25, exactly min_trade -> traded; B: +0.125 -> stays 0.25; C: -0.125, under min_trade,
    # but a sale to zero is always done; D: new and 0.125 -> not bought; E: new, 0.5 -> bought
    assert ex.trades(current, target).to_dict() == {"A": 0.75, "B": 0.25, "E": 0.5}
    assert list(ex.small(current, target)) == ["B", "D"]
    assert Execution().trades(current, target) is target                       # 0: trade everything


def test_kept_drift_never_turns_into_a_loan_the_buys_give_way():
    ex = Execution(min_trade=0.125)
    current = pd.Series({"A": 0.6, "B": 0.3})                               # cash 0.1
    target = pd.Series({"A": 0.5, "B": 0.25, "C": 0.25})                    # cash 0
    # A -0.1 and B -0.05 are small: kept at 0.6 and 0.3. C in full would make 1.15;
    # the one buy gives way by the 0.15 over: C 0.25 - 0.15 = 0.1, the book back to 1.0
    got = ex.trades(current, target)
    assert got.to_dict() == pytest.approx({"A": 0.6, "B": 0.3, "C": 0.1})
    # kept drift alone over the target: no buys at all, sales still done
    current = pd.Series({"A": 0.55, "B": 0.45})
    target = pd.Series({"A": 0.45, "B": 0.0, "C": 0.55})                    # A -0.1 kept; B sold; C bought
    assert ex.trades(current, target).to_dict() == pytest.approx({"A": 0.55, "C": 0.45})
    target = pd.Series({"A": 0.45, "C": 0.05, "D": 0.5})                    # C small, not bought
    assert ex.trades(pd.Series({"A": 0.55, "B": 0.45}), target).to_dict() == pytest.approx({"A": 0.55, "D": 0.45})


@pytest.mark.parametrize("kw, match", [({"fill": "next_week"}, "fill must be"), ({"min_trade": 1.0}, "share of NAV"),
                                       ({"min_trade": -0.01}, "share of NAV")])
def test_execution_refuses_a_bad_setting(kw, match):
    with pytest.raises(ValueError, match=match):
        Execution(**kw)


def test_fill_and_execution_fill_are_one_setting():
    class Short(Weights):
        fill = "next_open"

    class Long(Weights):
        execution = Execution(fill="same_close", min_trade=0.01)

    class NoFill(Weights):
        execution = Execution(min_trade=0.01)

    assert (Short.fill, Short.execution.fill) == ("next_open", "next_open")
    assert (Long.fill, Long.execution.fill) == ("same_close", "same_close")
    assert (NoFill.fill, NoFill.execution) == ("next_close", Execution(fill="next_close", min_trade=0.01))
    with pytest.raises(TypeError, match="give one"):
        class Both(Weights):
            fill = "next_open"
            execution = Execution(fill="same_close")


@pytest.mark.parametrize("old, new", [("universe", "select"), ("scores", "update"), ("target", "create_targets")])
def test_a_strategy_with_the_old_step_names_is_refused(old, new):
    with pytest.raises(TypeError, match=f"{old}\\(\\) is now {new}\\(\\)"):
        type("Old", (Weights,), {old: lambda self, *a: None})


def test_a_strategy_without_steps_4_5_keeps_the_old_record_keys():
    """describe() feeds the registry version: no new keys for steps 4-5."""
    assert set(SueLargeCaps().describe()) == {"name", "class", "params", "schedule", "fill"}

    class Set(Weights):
        risk = (MaxWeight(0.1),)
        execution = Execution(min_trade=0.01)
    d = Set().describe()
    assert d["risk"] == [{"model": "MaxWeight", "cap": 0.1}] and d["execution"] == {"min_trade": 0.01}


class Daily(Weights):
    schedule = Schedule.daily()


def test_min_trade_in_the_backtest_skips_the_drift_rebalances(tmp_path):
    data = world(tmp_path)
    args = dict(costs=NoCosts(), fill="same_close")
    every = simulate(Daily(weights={"A": 0.5, "C": 0.5}), data, "2024-01-25", "2024-02-05", **args)
    # Jan 26: A +10%, C +1% -> A at 0.55 / 1.055; back to 0.5 trades that much each way
    assert every.daily.loc["2024-01-26", "turnover"] == pytest.approx(0.55 / 1.055 - 0.5)

    class Lazy(Daily):
        execution = Execution(min_trade=0.05)
    lazy = simulate(Lazy(weights={"A": 0.5, "C": 0.5}), data, "2024-01-25", "2024-02-05", **args)
    # A's weight never drifts 0.05 from 0.5 (at most 0.5109 on Feb 2): only the first buy trades
    assert lazy.daily["turnover"].to_dict() == {d: (0.5 if d == DAYS[0] else 0.0) for d in DAYS}
    assert lazy.daily.loc["2024-02-02", "cash"] == pytest.approx(0.0, abs=1e-15)


@pytest.mark.parametrize("fill", ["same_close", "next_close", "next_open"])
def test_toy_engines_agree_with_risk_and_min_trade(tmp_path, fill):
    class Both(Daily):
        risk = (MaxSectorExposure(0.6), MaxWeight(0.45))
        execution = Execution(min_trade=0.02)
    s, data = Both(weights={"A": 0.5, "B": 0.2, "C": 0.3}), sectors(tmp_path)
    loop = simulate(s, data, "2024-01-25", "2024-02-05", costs=SizeTier(), fill=fill)
    same(loop, simulate_fast(s, data, "2024-01-25", "2024-02-05", costs=SizeTier(), fill=fill))
    t = loop.daily["turnover"]
    assert (t.iloc[1:] == 0).any() and (t.iloc[1:] > 0).any()       # some drift skipped, some traded


def test_real_engines_agree_with_risk_and_min_trade(engine_data):
    class Capped(SueLargeCaps):
        risk = (MaxSectorExposure(0.25), MaxWeight(0.03))
        execution = Execution(min_trade=0.002)
    s = Capped()
    loop = simulate(s, engine_data, "2024-01-01", "2025-06-30")
    same(loop, simulate_fast(s, engine_data, "2024-01-01", "2025-06-30"))
    bad = [(d, round(float(t.max()), 4)) for d, t in loop.targets.items() if t.max() > 0.03 + 1e-12]
    assert len(loop.targets) == 18 and bad == []


# ---------------------------------------------------------------------------
# the paper paths: the same rules
# ---------------------------------------------------------------------------
def test_the_shadow_ledger_skips_changes_under_min_trade(tmp_path):
    class Lazy(Pick):
        execution = Execution(min_trade=0.05)
    data = paper_market(tmp_path)
    got = {}
    for s in (Pick(), Lazy()):
        led = Ledger(s.name, root=tmp_path / type(s).__name__)
        paper.run(s, "2024-01-31", account=100_000, data=data, costs=NoCosts(), ledger=led)
        paper.mark(s, "2024-02-01", data=data, costs=NoCosts(), ledger=led)              # filled
        dec = paper.run(s, "2024-02-02", account=100_000, data=data, costs=NoCosts(), ledger=led, force=True)
        got[type(s).__name__] = dec.set_index("ticker")["order_shares"].to_dict()
    # Feb 2: back to half each in whole shares - a few hundred to a few thousand dollars a name...
    assert got["Pick"]["A"] != 0 and got["Pick"]["B"] != 0
    # ...unless the change is under 5% of NAV ($5,000)
    assert got["Lazy"] == {"A": 0, "B": 0}


def test_ibkr_paper_applies_min_trade_then_its_500_dollar_floor(tmp_path, monkeypatch):
    monkeypatch.setattr(daily, "MAX_ORDER", 1.0)                   # two names: each is half the sleeve
    class Lazy(Hold):
        execution = Execution(min_trade=0.05)
    got = {}
    for s in (Hold(), Lazy()):
        data, broker = ib_market(tmp_path), FakeBroker()
        book = daily.Book("hold", root=tmp_path / type(s).__name__)
        book.register(s, 100_000, broker.account)
        daily.decide(book, s, data, JAN31, sessions())
        daily.submit(book, broker, "test", now=at("2024-02-01", 10))
        broker.fill_all(close_of(data, "2024-02-01"), "2024-02-01")
        daily.sync(book, broker)
        got[type(s).__name__] = daily.decide(book, s, data, pd.Timestamp("2024-02-01"), sessions())["orders"]
    # B's drift is ~$2.5k: over the $500 floor, under 5% of a $100k sleeve
    assert {x["ticker"] for x in got["Hold"]} >= {"B"}
    assert got["Lazy"] == []


@pytest.mark.parametrize("fill", ["same_close", "next_open"])
def test_ibkr_paper_refuses_a_fill_it_cannot_place(tmp_path, fill):
    class Other(Hold):
        pass
    Other.fill = fill
    data, broker = ib_market(tmp_path), FakeBroker()
    book = daily.Book("hold", root=tmp_path / "ib")
    with pytest.raises(ValueError, match="只下 MOC"):
        book.register(Other(), 100_000, broker.account)
    assert not book.exists
    book.register(Hold(), 100_000, broker.account)                 # a book registered before, decided with another fill
    with pytest.raises(ValueError, match="只下 MOC"):
        daily.decide(book, Other(), data, JAN31, sessions())


class Rotate(Strategy):
    """Day one A and B; afterwards A a bit lower (a small change), B out, C in."""
    name = "rotate"
    schedule = Schedule.daily()
    execution = Execution(min_trade=0.1)

    def decide(self, ctx):
        first = ctx.portfolio.empty
        return pd.Series({"A": 0.5, "B": 0.5} if first else {"A": 0.45, "C": 0.55})


def test_both_paper_paths_give_way_on_the_buys_like_the_backtest(tmp_path, monkeypatch):
    """A keeps its ~0.5 (a -0.05 change is under 0.1), so C gets what is left, not 0.55."""
    monkeypatch.setattr(daily, "MAX_ORDER", 1.0)
    data, broker = ib_market(tmp_path), FakeBroker()
    book = daily.Book("rotate", root=tmp_path / "ib")
    book.register(Rotate(), 100_000, broker.account)
    daily.decide(book, Rotate(), data, JAN31, sessions())
    daily.submit(book, broker, "test", now=at("2024-02-01", 10))
    broker.fill_all(close_of(data, "2024-02-01"), "2024-02-01")
    daily.sync(book, broker)
    o = daily.decide(book, Rotate(), data, pd.Timestamp("2024-02-01"), sessions())
    close, held = close_of(data, "2024-02-01"), book.load()["shares"]
    orders = {x["ticker"]: x for x in o["orders"]}
    assert set(orders) == {"B", "C"} and orders["B"]["shares"] == held["B"]          # A untouched, B all sold
    assert orders["C"]["shares"] * close["C"] == pytest.approx(o["nav"] - held["A"] * close["A"], abs=close["C"])

    pdata, led = paper_market(tmp_path), Ledger("rotate", root=tmp_path / "ledger")
    paper.run(Rotate(), "2024-01-31", account=100_000, data=pdata, costs=NoCosts(), ledger=led, force=True)
    state = paper.mark(Rotate(), "2024-02-01", data=pdata, costs=NoCosts(), ledger=led)
    dec = paper.run(Rotate(), "2024-02-01", account=100_000, data=pdata, costs=NoCosts(), ledger=led, force=True)
    dec = dec.set_index("ticker")
    assert dec.loc["A", "order_shares"] == 0 and dec.loc["B", "target_shares"] == 0
    assert dec.loc["C", "order_shares"] * dec.loc["C", "price"] == pytest.approx(
        state.nav - state.positions["A"], abs=dec.loc["C", "price"])
