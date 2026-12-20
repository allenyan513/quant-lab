"""ql live (quantlab/live/trade.py, ibkr.py, cli/live.py): the orders copy the paper account's weights onto the IBKR account;
only paper accounts (DU...) logged in to the Gateway; paper must have traded the last day; a send goes only before the open,
once per strategy and day, and one IBKR account trades one strategy. Always a FakeBroker: no Gateway in tests."""
import json
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from quantlab.cli import live as live_cli
from quantlab.cli import main
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data.store import updated_through
from quantlab.engine import registry
from quantlab.live import ibkr, trade
from quantlab.live.ibkr import LiveError
from quantlab.testing.live import FakeBroker, stock

BEFORE_OPEN = datetime(2025, 1, 2, 13, 0, tzinfo=UTC)      # 08:00 ET on D (the fake data ends 2024-12-31, D = 2025-01-02)


# -- The orders (pure) --

CLOSES = {1: 100.0, 2: 50.0, 3: 20.0, 4: 10.0}
SYMBOLS = {1: "AAA", 2: "BBB", 3: "CCC", 4: "DDD"}


def test_orders_new_exit_add_trim():
    weights = {1: 0.50, 2: 0.30, 4: 0.10}              # net liq 100,000 -> budget 99,000
    held = {2: 500, 3: 100, 4: 1100}
    out, skipped = trade.orders(weights, CLOSES, SYMBOLS, held, 100_000)
    by = {o["symbol"]: o for o in out}
    assert by["AAA"]["quantity"] == 495 and by["AAA"]["why"] == "new"            # trunc(0.5 * 99,000 / 100)
    assert by["CCC"]["quantity"] == -100 and by["CCC"]["why"] == "exit"          # not in the target: sold, however small
    assert by["DDD"]["quantity"] == -110 and by["DDD"]["why"] == "trim"          # 990 wanted, 1,100 held
    assert by["BBB"]["quantity"] == 94 and by["BBB"]["why"] == "add"             # 594 wanted, 500 held ($4,700 >= 0.5%)
    assert skipped == []


def test_small_differences_are_left_alone():
    out, skipped = trade.orders({1: 0.50}, CLOSES, SYMBOLS, {1: 491}, 100_000)   # 495 wanted: 4 shares, $400 < 0.5% ($500)
    assert out == [] and skipped == [{"symbol": "AAA", "quantity": 4, "why": "under 0.5% of net liq"}]


def test_short_targets():
    out, _ = trade.orders({1: -0.20}, CLOSES, SYMBOLS, {}, 100_000)
    assert out[0]["quantity"] == -198 and out[0]["why"] == "new"


def test_target_quantities_add_open_orders():
    day = {"positions": [{"sid": 1, "quantity": 10}, {"sid": 2, "quantity": 5}],
           "orders_next": [{"sid": 2, "quantity": -5, "status": "open"}, {"sid": 3, "quantity": 7, "status": "open"},
                           {"sid": 4, "quantity": 9, "status": "cancelled"}]}
    assert trade.target_quantities(day) == {1: 10, 3: 7}


# -- IBKR values (no Gateway) --

def test_symbols_round_trip():
    assert ibkr.to_ibkr("BRK-B") == "BRK B" and ibkr.from_ibkr("BRK B") == "BRK-B"
    assert ibkr.from_ibkr(ibkr.to_ibkr("AAPL")) == "AAPL"


def test_holdings_and_money_from_ib_async_objects():
    c = SimpleNamespace(symbol="BRK B", secType="STK", currency="USD", conId=72063691)
    positions = [SimpleNamespace(account="DU1", contract=c, position=3.0, avgCost=400.0),
                 SimpleNamespace(account="DU2", contract=c, position=1.0, avgCost=400.0),
                 SimpleNamespace(account="DU1", contract=c, position=0.0, avgCost=0.0)]
    assert ibkr.holdings(positions, "DU1") == [ibkr.Holding("BRK-B", 3.0, "STK", "USD", 72063691)]
    rows = [SimpleNamespace(account="DU1", tag="NetLiquidation", value="1000.5", currency="USD"),
            SimpleNamespace(account="DU1", tag="TotalCashValue", value="20", currency="USD"),
            SimpleNamespace(account="DU1", tag="BuyingPower", value="4000", currency="USD")]
    assert ibkr.money(rows, "DU1") == (1000.5, 20.0)
    with pytest.raises(LiveError, match="no net liquidation"):
        ibkr.money(rows[1:], "DU1")


@pytest.mark.parametrize(("account", "logged_in", "message"), [
    ("", ["DU1"], "no IBKR account set"),
    ("U1234567", ["U1234567"], "not an IBKR paper account"),
    ("DU7", ["DU1"], "not logged in to this Gateway"),
])
def test_account_guard(account, logged_in, message):
    with pytest.raises(LiveError, match=message):
        ibkr.check_account(account, logged_in)


def test_a_real_account_is_refused_before_connecting():
    with pytest.raises(LiveError, match="not an IBKR paper account"):
        ibkr.Ibkr.connect("U1234567", send=True)


# -- A plan on the fake data --

@pytest.fixture
def settings(fresh_store):
    return Settings(data_root=fresh_store.root, code_version="test", ib_account="DU1234567")


def write_paper(root, name="daily", latest=None, next_open=None, positions=(), orders_next=(), equity=100_000.0):
    folder = root / "paper" / name
    (folder / "a1").mkdir(parents=True)
    (folder / "index.json").write_text(json.dumps({"strategy": name, "accounts": [{"id": "a1", "status": "running"}]}))
    (folder / "a1" / "index.json").write_text(json.dumps({"latest": latest, "next_open": next_open, "days": []}))
    (folder / "a1" / f"{latest}.json").write_text(json.dumps({"equity": equity, "positions": list(positions),
                                                             "orders_next": list(orders_next), "data_version": "v1"}))


@pytest.fixture
def days(fresh_store):
    last = updated_through(fresh_store)
    return last, cal.next_session(last)


@pytest.fixture
def paper_daily(settings, days):
    # paper holds SPY (sid 1) and is buying XYZ-A (sid 10) at the next open
    write_paper(settings.data_root, latest=days[0].isoformat(), next_open=days[1].isoformat(),
                positions=[{"sid": 1, "symbol": "SPY", "quantity": 100}],
                orders_next=[{"sid": 10, "symbol": "XYZ.A", "quantity": 50, "status": "open"}])


def test_plan_copies_the_paper_weights(settings, fresh_store, days, paper_daily):
    broker = FakeBroker(net_liq=200_000, holdings=[stock("QQQ", 3), stock("SPY 250117C00600000", 1, sec_type="OPT"),
                                                   stock("ZZZZ", 7)])
    plan = trade.make_plan(settings, fresh_store, "daily", broker)
    assert (plan.last_close, plan.open, plan.paper["account"]) == (days[0], days[1], "a1")
    by = {o["symbol"]: o for o in plan.orders}
    assert set(by) == {"SPY", "XYZ-A", "QQQ"}                  # FMP spelling, as IBKR is asked (to_ibkr makes it XYZ A)
    assert by["QQQ"]["quantity"] == -3 and by["QQQ"]["why"] == "exit"     # held at IBKR, not by the strategy
    # the account is twice paper's equity: twice paper's 100 shares, less the 1% cash buffer (truncated)
    assert by["SPY"]["quantity"] in (197, 198) and by["SPY"]["why"] == "new"
    assert all(o["conid"] for o in plan.orders)
    assert any("not a US stock" in w for w in plan.warnings) and any("ZZZZ" in w for w in plan.warnings)


def test_a_stock_ibkr_does_not_know_is_not_ordered(settings, fresh_store, paper_daily):
    plan = trade.make_plan(settings, fresh_store, "daily", FakeBroker(unknown=("XYZ-A",)))
    assert "XYZ-A" not in {o["symbol"] for o in plan.orders}
    assert any("IBKR doesn't know" in w for w in plan.warnings)


def test_paper_must_have_traded_the_last_day(settings, fresh_store, days):
    with pytest.raises(LiveError, match="no running paper account"):
        trade.make_plan(settings, fresh_store, "daily", FakeBroker())
    write_paper(settings.data_root, latest=cal.prev_session(days[0]).isoformat(), next_open=days[0].isoformat())
    with pytest.raises(LiveError, match="paper must trade"):
        trade.make_plan(settings, fresh_store, "daily", FakeBroker())


# -- Sending --

def test_send_once_before_the_open(settings, fresh_store, days, paper_daily):
    broker = FakeBroker()
    plan = trade.make_plan(settings, fresh_store, "daily", broker)
    path = trade.send(settings, plan, broker, now=BEFORE_OPEN)
    body = json.loads(path.read_text())
    assert path == settings.data_root / "live" / "daily" / f"{days[1]}.json"
    assert body["account"] == "DU1234567" and body["paper"]["day"] == days[0].isoformat()
    assert {r for _, r in broker.sent} == {f"ql:daily:{days[1]}"} and len(broker.sent) == len(plan.orders)
    assert all(o["status"] == "PreSubmitted" for o in body["orders"])
    with pytest.raises(LiveError, match="sent already"):
        trade.send(settings, plan, broker, now=BEFORE_OPEN)
    assert json.loads(path.read_text()) == body                # never rewritten


def test_no_send_after_the_open(settings, fresh_store, paper_daily):
    broker = FakeBroker()
    plan = trade.make_plan(settings, fresh_store, "daily", broker)
    with pytest.raises(LiveError, match=r"open .* has passed"):
        trade.send(settings, plan, broker, now=datetime(2025, 1, 2, 14, 30, tzinfo=UTC))   # 09:30 ET
    assert broker.sent == []


def test_one_account_one_strategy(settings, fresh_store, days, paper_daily):
    other = settings.data_root / "live" / "other" / f"{cal.prev_session(days[1])}.json"
    other.parent.mkdir(parents=True)
    other.write_text(json.dumps({"account": "DU1234567"}))
    broker = FakeBroker()
    plan = trade.make_plan(settings, fresh_store, "daily", broker)
    with pytest.raises(LiveError, match="trades other already"):
        trade.send(settings, plan, broker, now=BEFORE_OPEN)


# -- The command line --

@pytest.fixture
def cli(settings, paper_daily, tmp_path, monkeypatch):
    root = tmp_path / "strategies"
    (root / "daily").mkdir(parents=True)
    (root / "daily" / "main.py").write_text("")
    monkeypatch.setattr(registry, "STRATEGIES", root)
    monkeypatch.setenv("QUANTLAB_DATA", str(settings.data_root))
    monkeypatch.setenv("QUANTLAB_IB_ACCOUNT", "DU1234567")
    monkeypatch.setattr(trade, "_now", lambda: BEFORE_OPEN)
    broker = FakeBroker()
    monkeypatch.setattr(live_cli, "connect", lambda settings, send=False: broker)
    return broker


def test_run_shows_and_sends_nothing(cli, capsys, settings):
    assert main(["live", "run", "daily"]) == 0
    out = capsys.readouterr().out
    assert "orders for the 2025-01-02 open" in out and "SPY" in out and "--send" in out
    assert cli.sent == [] and cli.closed and not (settings.data_root / "live").exists()


def test_send_asks_first(cli, monkeypatch, settings):
    monkeypatch.setattr(live_cli, "confirm", lambda q: False)
    assert main(["live", "run", "daily", "--send"]) == 1 and cli.sent == []
    monkeypatch.setattr(live_cli, "confirm", lambda q: None)              # no terminal to ask on
    assert main(["live", "run", "daily", "--send"]) == 2 and cli.sent == []
    monkeypatch.setattr(live_cli, "confirm", lambda q: True)
    assert main(["live", "run", "daily", "--send"]) == 0 and cli.sent
    assert (settings.data_root / "live" / "daily" / "2025-01-02.json").is_file()


def test_check(cli, capsys):
    cli.real = cli.real.__class__("DU1234567", 1000.0, 10.0, [stock("SPY", 2)])
    assert main(["live", "check"]) == 0
    out = capsys.readouterr().out
    assert "DU1234567" in out and "SPY" in out
