"""Paper trading on the made-up market of test_engine.py."""

import numpy as np
import pandas as pd
import pytest

from qf.live import paper
from qf.live.ledger import Ledger
from qf.sim.costs import NoCosts, SizeTier
from qf.sim.engine import simulate
from qf.strategy import Schedule, Strategy
from test_engine import DAYS, RET, world


class Pick(Strategy):
    name = "pick"
    schedule = Schedule.month_end()
    fill = "next_close"
    params = {"weights": {"A": 0.5, "B": 0.5}}

    def decide(self, ctx):
        return pd.Series(self.params["weights"], dtype=float)


def market(tmp_path, delist=None):
    d = world(tmp_path, delist)
    lst = pd.DataFrame({"sid": list(RET), "month": pd.Period("2024-01", "M"),
                        "month_end": pd.Timestamp("2024-01-31"), "ticker": list(RET)})
    return d.replace(listings=lst)


def test_decision_waits_for_its_fill_then_tracks_the_backtest(tmp_path):
    data, led = market(tmp_path), Ledger("pick", root=tmp_path / "ledger")
    dec = paper.run(Pick(), "2024-01-31", account=100_000, data=data, costs=NoCosts(), ledger=led)
    assert set(dec["ticker"]) == {"A", "B"} and (dec["order_shares"] > 0).all()
    assert (led.dir / "orders" / "2024-01-31.csv").exists()
    assert led.load().pending == "2024-01-31"
    s = paper.mark(Pick(), DAYS[-1], data=data, costs=NoCosts(), ledger=led)
    assert s.pending is None and len(s.positions) == 2
    fills = led.table("fills.csv")
    assert list(fills["date"].dt.strftime("%Y-%m-%d").unique()) == ["2024-02-01"]   # next close
    bt = simulate(Pick(), data, "2024-01-01", "2024-01-31", costs=NoCosts(), fill="next_close")
    # whole shares and cash left over: within 0.1% of the backtest
    assert s.nav / 100_000 == pytest.approx(bt.daily["nav"].iloc[-1], rel=1e-3)


def test_costs_are_paid_at_the_fill(tmp_path):
    data, led = market(tmp_path), Ledger("pick", root=tmp_path / "ledger")
    paper.run(Pick(), "2024-01-31", account=100_000, data=data, costs=SizeTier(), ledger=led)
    paper.mark(Pick(), DAYS[-1], data=data, costs=SizeTier(), ledger=led)
    fills = led.table("fills.csv")
    traded = (fills["shares"] * fills["price"]).abs()
    rate = fills["ticker"].map({"A": .0005, "B": .0015})                 # $50B and $5B tiers
    assert fills["cost"].to_numpy() == pytest.approx((traded * rate).to_numpy())


def test_a_delisting_turns_into_cash(tmp_path):
    delist = [{"sid": "A", "ticker": "A", "month": pd.Period("2024-02", "M"),
               "last_trade": pd.Timestamp("2024-02-02"), "kind": "forced", "delist_return": -0.30}]
    data, led = market(tmp_path, delist), Ledger("pick", root=tmp_path / "ledger")
    paper.run(Pick(), "2024-01-31", account=100_000, data=data, costs=NoCosts(), ledger=led)
    s = paper.mark(Pick(), DAYS[-1], data=data, costs=NoCosts(), ledger=led)
    assert list(s.positions) == ["B"] and s.cash > 30_000


def test_the_default_account_is_a_million_on_the_command_line_too(tmp_path, monkeypatch):
    import qf.__main__ as cli
    data, led = market(tmp_path), Ledger("pick", root=tmp_path / "ledger")
    paper.run(Pick(), "2024-01-31", data=data, costs=NoCosts(), ledger=led)
    assert led.registration()["account"] == paper.ACCOUNT == 1_000_000
    seen = []
    monkeypatch.setattr(cli, "find_strategy", lambda name: Pick())
    monkeypatch.setattr(paper, "run", lambda strat, as_of, account: seen.append(account) or pd.DataFrame())
    cli.main(["paper", "run", "pick"])
    cli.main(["paper", "run", "pick", "--account", "250000"])
    assert seen == [1_000_000, 250_000]


def test_only_on_schedule_dates(tmp_path):
    data, led = market(tmp_path), Ledger("pick", root=tmp_path / "ledger")
    with pytest.raises(ValueError):
        paper.run(Pick(), "2024-01-30", data=data, ledger=led)


def test_compare_and_check_against_the_backtest(tmp_path):
    data, led = market(tmp_path), Ledger("pick", root=tmp_path / "ledger")
    paper.run(Pick(), "2024-01-31", account=100_000, data=data, costs=SizeTier(), ledger=led)
    paper.mark(Pick(), DAYS[-1], data=data, costs=SizeTier(), ledger=led)
    c = paper.compare(Pick(), data, led)
    assert c.index[0] == pd.Timestamp("2024-01-31") and (c.iloc[0] == 1.0).all()
    assert c["paper"].iloc[-1] == pytest.approx(c["backtest"].iloc[-1], rel=1e-3)   # whole shares aside
    assert list(c.columns) == ["paper", "backtest", "universe_equal", "universe_size"]
    ok = paper.check(Pick(), "2024-01-31", data, led)
    assert set(ok["status"]) == {"same"} and set(ok["ticker"]) == {"A", "B"}
    # a decision written on other data: one weight changed, one company swapped
    f = led.dir / "decisions" / "2024-01-31.csv"
    d = pd.read_csv(f, dtype={"sid": str})
    d.loc[d["sid"] == "A", "target_weight"] = 0.6
    d.loc[d["sid"] == "B", "sid"] = "C"
    d.to_csv(f, index=False)
    bad = paper.check(Pick(), "2024-01-31", data, led)
    assert dict(zip(bad.index, bad["status"])) == {"A": "weight", "C": "paper only", "B": "backtest only"}
    assert led.decisions() == ["2024-01-31"] and len(led.orders("2024-01-31")) == 2
