"""ql live (quantlab/live/trade.py, ibkr.py, cli/live.py; engine/paper.py real_open): a strategy trades an IBKR paper account.
The account is the broker's, a day's open is the broker's (its executions fill the waiting orders, the rest are canceled,
its cash and positions are taken), orders are written and sent only on request, once per open and before it. Only paper
accounts (DU...) logged in to the Gateway. Always a FakeBroker: no Gateway in tests."""
import json
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
from test_live_session import COUNTS, _session

from quantlab.cli import live as live_cli
from quantlab.cli import main
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.engine import registry
from quantlab.live import ibkr, node, paper, trade
from quantlab.live.ibkr import LiveError
from quantlab.testing import cases as K
from quantlab.testing.live import FakeBroker, stock

D0, D1, D2, D3 = date(2024, 12, 2), date(2024, 12, 3), date(2024, 12, 4), date(2024, 12, 5)
EVENING = {d: datetime(d.year, d.month, d.day, 23, 0, tzinfo=UTC) for d in (D0, D1, D2, D3)}     # 18:00 ET: after the close

CODE = """from quantlab.strategy import *

class Daily(Algorithm):
    def initialize(self):
        self.set_cash(100_000)                         # not used live: the account is the broker's
        self.spy = self.add_equity("SPY").symbol
        self.mornings = 0
        self.schedule.on(self.date_rules.every_day(self.spy), self.time_rules.at(9, 0), self.morning)
    def morning(self):
        self.mornings += 1
        self.market_order(self.spy, 2, tag=f"morning {self.mornings}")
"""


# -- The engine: an open that happened at a real broker --

def test_a_real_open_takes_the_brokers_fills_and_account(cut, tmp_path, runner):
    project = runner.project(COUNTS, name="counts")
    first = date(2024, 12, 23)
    days = cal.sessions_between(first, date(2024, 12, 31))
    session = _session(project, cut, tmp_path, account={"cash": 50_000.0, "positions": [], "orders": [], "next_order_id": None},
                       resume=True)
    spy = lambda q, avg: [{"sid": K.SPY, "quantity": q, "avg_price": avg}] if q else []     # noqa: E731
    state = session.advance(cut(days[0]), {"cash": 50_000.0, "positions": [], "fills": []})
    assert state["days"][-1]["equity"] == 50_000.0 and state["fills"] == []
    [o] = state["open_orders"]                               # the next morning's order (the first morning was the warm-up)
    assert (o["quantity"], o["tag"]) == (2.0, "morning 2")

    # the broker filled it: its price and fee, not the data's open; its cash and average cost
    state = session.advance(cut(days[1]), {"cash": 49_797.0, "positions": spy(2, 101.5),
                                           "fills": [{"sid": K.SPY, "quantity": 2, "price": 101.0, "fee": 1.0}]})
    [f] = state["fills"]
    assert (f["day"], f["order_id"], f["quantity"], f["price"], f["fee"]) == (str(days[1]), o["order_id"], 2.0, 101.0, 1.0)
    assert state["cash"] == 49_797.0 and [(p["quantity"], p["avg_price"]) for p in state["positions"]] == [(2.0, 101.5)]

    # no execution for the next one (it was not sent): canceled; the account is still the broker's (a dividend came in)
    [o3] = state["open_orders"]
    state = session.advance(cut(days[2]), {"cash": 49_802.5, "positions": spy(2, 101.5), "fills": []})
    assert {r["order_id"]: r["status"] for r in state["orders"]}[o3["order_id"]] == "canceled" and len(state["fills"]) == 1
    assert state["cash"] == 49_802.5 and state["positions"][0]["quantity"] == 2.0
    log = (tmp_path / "s" / "log.txt").read_text()
    assert "the broker has no execution for it" in log and "Account taken from the broker" in log and "cash 49,797.00 -> 49,802.50" in log

    # a part of the next one (4 ordered, 1 filled), and a position sold elsewhere
    [o4] = state["open_orders"]
    state = session.advance(cut(days[3]), {"cash": 49_700.0, "positions": spy(1, 102.0),
                                           "fills": [{"sid": K.SPY, "quantity": 1, "price": 102.0, "fee": 0.5}]})
    assert (state["fills"][-1]["order_id"], state["fills"][-1]["quantity"]) == (o4["order_id"], 1.0)
    assert state["positions"][0]["quantity"] == 1.0          # 2 + 1 by the fills; the broker has 1: taken as it is
    assert "SPY 3 -> 1" in (tmp_path / "s" / "log.txt").read_text()
    session.close()


# -- IBKR values (no Gateway) --

def test_symbols_round_trip():
    assert ibkr.to_ibkr("BRK-B") == "BRK B" and ibkr.from_ibkr("BRK B") == "BRK-B"
    assert ibkr.from_ibkr(ibkr.to_ibkr("AAPL")) == "AAPL"


def test_holdings_money_and_executions_from_ib_async_objects():
    c = SimpleNamespace(symbol="BRK B", secType="STK", currency="USD", conId=72063691)
    positions = [SimpleNamespace(account="DU1", contract=c, position=3.0, avgCost=400.0),
                 SimpleNamespace(account="DU2", contract=c, position=1.0, avgCost=400.0),
                 SimpleNamespace(account="DU1", contract=c, position=0.0, avgCost=0.0)]
    assert ibkr.holdings(positions, "DU1") == [ibkr.Holding("BRK-B", 3.0, "STK", "USD", 72063691, 400.0)]
    rows = [SimpleNamespace(account="DU1", tag="NetLiquidation", value="1000.5", currency="USD"),
            SimpleNamespace(account="DU1", tag="TotalCashValue", value="20", currency="USD"),
            SimpleNamespace(account="DU1", tag="BuyingPower", value="4000", currency="USD")]
    assert ibkr.money(rows, "DU1") == (1000.5, 20.0)
    with pytest.raises(LiveError, match="no net liquidation"):
        ibkr.money(rows[1:], "DU1")

    def fill(side, shares, price, ref="ql:daily:2024-12-03", account="DU1", fee=1.25, sec="STK"):
        return SimpleNamespace(contract=SimpleNamespace(symbol="BRK B", secType=sec),
                               execution=SimpleNamespace(acctNumber=account, orderRef=ref, side=side, shares=shares, price=price),
                               commissionReport=SimpleNamespace(commissionAndFees=fee))
    got = ibkr.executions([fill("BOT", 3, 400.5), fill("SLD", 1, 401.0, fee=None), fill("BOT", 9, 1.0, ref="by hand"),
                           fill("BOT", 9, 1.0, account="DU2"), fill("BOT", 9, 1.0, sec="OPT")], "DU1", "ql:daily:2024-12-03")
    assert got == [{"symbol": "BRK-B", "quantity": 3.0, "price": 400.5, "fee": 1.25},
                   {"symbol": "BRK-B", "quantity": -1.0, "price": 401.0, "fee": 0.0}]


NOT_YET = ("Warning 399, reqId 28: Order Message:\nBUY 10 SPY ARCA\n"
           "Warning: Your order will not be placed at the exchange until 2026-12-21 09:30:00 US/Eastern.")


def test_a_warning_from_ibkr_is_a_note_not_an_error():
    """Found on the first real send (2026-12-20): before the open IBKR answers every order with warning 399, and the screen
    called all 26 orders "not accepted" though IBKR had taken them."""
    def entry(message, code):
        return SimpleNamespace(message=message, errorCode=code)
    assert ibkr.said([entry("", 0), entry(NOT_YET, 399)]) == {"error": None, "note": NOT_YET}
    refused = "Error 201, reqId 29: Order rejected - reason: no trading permission"
    assert ibkr.said([entry("", 0), entry(NOT_YET, 399), entry(refused, 201)]) == {"error": refused, "note": NOT_YET}
    assert ibkr.said([entry("", 0)]) == {"error": None, "note": None}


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


# -- The trader, on a fake broker --

@pytest.fixture
def daily(tmp_path, monkeypatch):
    root = tmp_path / "strategies"
    (root / "daily").mkdir(parents=True)
    (root / "daily" / "main.py").write_text(CODE)
    (root / "daily" / "config.json").write_text("{}")
    monkeypatch.setattr(registry, "STRATEGIES", root)
    return root


@pytest.fixture
def settings(tmp_path):
    return Settings(data_root=tmp_path / "data", code_version="test", ib_account="DU1234567")


@pytest.fixture
def broker(monkeypatch):
    """The account at IBKR: $250,000, nothing held. Every connection of trade.py gets it; `connects` counts them."""
    b = FakeBroker(net_liq=250_000.0, cash=250_000.0)
    b.connects = []
    monkeypatch.setattr(trade, "connect", lambda settings, send=False: b.connects.append(send) or b)
    return b


@pytest.fixture
def desk(settings, daily, cut, broker):
    """evening(day): the trader's tick once the data reaches `day` (the fake data cut at its close); fill(day, q, price): the
    broker executed the order sent for `day`'s open."""
    traders = [trade.Trader(settings)]

    class Desk:
        root = settings.data_root

        def evening(self, day: date, **kw):
            s = paper.PaperStrategy("daily", daily / "daily", registry.code_fingerprint(daily / "daily") or "")
            return traders[-1].tick(cut(day), s, day, now=kw.pop("now", EVENING[day]), **kw)

        def trader(self, **kw):
            traders[-1].close()
            traders.append(trade.Trader(settings, **kw))
            return traders[-1]

        def fill(self, day: date, quantity: float, price: float, fee: float = 1.0):
            broker.executed[(day, trade.ref("daily", day))] = [{"symbol": "SPY", "quantity": quantity, "price": price, "fee": fee}]
            held = sum(h.quantity for h in broker.real.holdings) + quantity
            cash = broker.real.cash - quantity * price - fee
            broker.real = ibkr.RealAccount(broker.real.account, cash + held * price, cash, [stock("SPY", held, avg_cost=price)])

        def day(self, d: date):
            return paper.read_day(settings.data_root, "daily", "a1", d, trade.KIND)
    yield Desk()
    traders[-1].close()


def test_the_account_is_the_brokers_and_nothing_is_sent(desk, broker, settings):
    state, detail = desk.evening(D0)
    assert state == "done" and "live/daily/a1/2024-12-02.json" in detail and "1 orders for 2024-12-03" in detail
    d0 = desk.day(D0)
    assert d0["cash"] == d0["equity"] == 250_000.0 and d0["positions"] == []          # the broker's money, not set_cash's
    assert d0["broker"] == {"account": "DU1234567", "net_liq": 250_000.0, "cash": 250_000.0} and d0["warnings"] == []
    assert [(o["symbol"], o["quantity"], o["tag"]) for o in d0["open_orders"]] == [("SPY", 2.0, "morning 2")]
    [a1] = paper.read_accounts(desk.root, "daily", trade.KIND)["accounts"]
    assert (a1["start"], a1["cash"], a1["broker"]) == ("2024-12-02", 250_000.0, "DU1234567")
    assert [s["reason"] for s in a1["segments"]] == ["new account"]
    assert broker.sent == [] and broker.connects == [False] and broker.closed          # read-only, one connection, closed
    w = trade.waiting(desk.root, "daily")
    assert (w["open"], w["broker"], w["sent"]) == (D1, "DU1234567", None) and [o["quantity"] for o in w["orders"]] == [2]
    assert desk.evening(D0)[0] == "skipped" and broker.connects == [False]             # nothing new: the Gateway is not called
    assert not (desk.root / "paper").exists()


def test_orders_sent_by_hand_fill_at_the_brokers_price(desk, broker, settings):
    desk.evening(D0)
    path = trade.send(settings, "daily", broker, now=EVENING[D0])
    record = json.loads(path.read_text())
    assert path == desk.root / "live" / "daily" / "sent" / "2024-12-03.json" and record["by"] == "hand"
    assert [(o["symbol"], o["quantity"], o["status"]) for o in record["orders"]] == [("SPY", 2, "PreSubmitted")]
    assert [(o["symbol"], o["quantity"], ref) for o, ref in broker.sent] == [("SPY", 2, "ql:daily:2024-12-03")]
    with pytest.raises(LiveError, match="were sent already"):
        trade.send(settings, "daily", broker, now=EVENING[D0])
    assert len(broker.sent) == 1

    desk.fill(D1, 2, 99.5)
    desk.evening(D1)
    d1 = desk.day(D1)
    [f] = d1["fills"]
    assert (f["symbol"], f["quantity"], f["price"], f["fee"]) == ("SPY", 2.0, 99.5, 1.0)       # IBKR's price, not the data's open
    assert d1["cash"] == 250_000.0 - 2 * 99.5 - 1.0 and [(p["symbol"], p["quantity"]) for p in d1["positions"]] == [("SPY", 2.0)]
    assert [o["tag"] for o in d1["open_orders"]] == ["morning 3"]                              # the strategy's own count goes on
    assert trade.waiting(desk.root, "daily")["sent"] is None                                   # the next open's are not sent yet


def test_orders_that_were_not_sent_are_canceled(desk, broker):
    desk.evening(D0)
    desk.evening(D1)                                                # nobody sent the orders for D1's open
    d1 = desk.day(D1)
    assert d1["fills"] == [] and d1["positions"] == [] and d1["cash"] == 250_000.0
    assert [o["tag"] for o in d1["open_orders"]] == ["morning 3"]   # only the new one waits
    assert any("the broker has no execution for it" in line for line in d1["log"])


def test_a_send_is_refused_after_the_open_and_on_another_account(desk, broker, settings):
    with pytest.raises(LiveError, match="has no live account yet"):
        trade.send(settings, "daily", broker, now=EVENING[D0])
    desk.evening(D0)
    with pytest.raises(LiveError, match=r"the 2024-12-03 open \(09:30 ET\) has passed"):
        trade.send(settings, "daily", broker, now=datetime(2024, 12, 3, 14, 30, tzinfo=UTC))       # 09:30 ET
    other = FakeBroker(account="DU7654321")
    with pytest.raises(LiveError, match="trades IBKR account DU1234567; the Gateway is logged in to DU7654321"):
        trade.send(settings, "daily", other, now=EVENING[D0])
    assert broker.sent == [] and other.sent == []
    broker.unknown = {"SPY"}                                        # IBKR doesn't know the stock: left out, and said
    record = json.loads(trade.send(settings, "daily", broker, now=EVENING[D0]).read_text())
    assert record["orders"] == [] and record["skipped"] == [{"symbol": "SPY", "quantity": 2, "why": "IBKR doesn't know this stock"}]


def test_what_the_strategy_cannot_trade_is_left_alone(desk, broker):
    broker.real = ibkr.RealAccount("DU1234567", 260_000.0, 250_000.0, [
        stock("SPY", 10, avg_cost=90.0), stock("ZZZZ", 5), stock("ESH5", 1, sec_type="FUT"), stock("SAP", 3, currency="EUR")])
    desk.evening(D0)
    d0 = desk.day(D0)
    assert [(p["symbol"], p["quantity"], p["avg_price"]) for p in d0["positions"]] == [("SPY", 10.0, 90.0)]
    [a1] = paper.read_accounts(desk.root, "daily", trade.KIND)["accounts"]
    assert a1["cash"] == d0["equity"] != 250_000.0 + 10 * 90.0      # the return counts from the first close, not from the cost
    assert paper.read_days(desk.root, "daily", "a1", trade.KIND)["statistics"]["Total Return"] == "0.00%"
    assert d0["warnings"] == ["ESH5 (FUT, USD) 1: not a US stock, left alone", "SAP (STK, EUR) 3: not a US stock, left alone",
                              "ZZZZ 5 shares: not in QuantLab's data, left alone"]


def test_a_short_the_account_came_with_can_be_bought_back(desk, broker):
    broker.real = ibkr.RealAccount("DU1234567", 249_000.0, 250_000.0, [stock("SPY", -10, avg_cost=100.0)])
    desk.evening(D0)                                                # a cash account never shorts, but this buy shrinks one
    d0 = desk.day(D0)
    assert [(p["symbol"], p["quantity"]) for p in d0["positions"]] == [("SPY", -10.0)]
    assert [(o["symbol"], o["quantity"]) for o in d0["open_orders"]] == [("SPY", 2.0)]


def test_a_closed_gateway_keeps_the_strategy_in_memory(desk, broker, monkeypatch):
    desk.evening(D0)
    ok = trade.connect

    def closed(settings, send=False):
        raise LiveError("can't reach IB Gateway at 127.0.0.1:4002 (ConnectionRefusedError)")
    monkeypatch.setattr(trade, "connect", closed)
    with pytest.raises(LiveError, match="can't reach IB Gateway"):
        desk.evening(D1)
    monkeypatch.setattr(trade, "connect", ok)
    desk.evening(D1)                                                # the Gateway is back: the same strategy carries on
    assert [o["tag"] for o in desk.day(D1)["open_orders"]] == ["morning 3"]      # its own count went on: it never left memory
    [a1] = paper.read_accounts(desk.root, "daily", trade.KIND)["accounts"]
    assert len(a1["segments"]) == 1                                 # no restart


def test_a_restart_goes_on_from_the_files_and_the_broker(desk, broker, settings):
    desk.evening(D0)
    trade.send(settings, "daily", broker, now=EVENING[D0])
    desk.trader()                                                   # the node was stopped and started
    desk.fill(D1, 2, 99.5)
    _state, detail = desk.evening(D1)
    assert "restarted: segment 2" in detail
    d1 = desk.day(D1)
    assert [f["quantity"] for f in d1["fills"]] == [2.0] and d1["positions"][0]["quantity"] == 2.0 and d1["segment"] == 2


def test_one_ibkr_account_trades_one_strategy(desk, broker, settings):
    desk.evening(D0)
    trade.check_free(settings.data_root, "daily", "DU1234567")      # its own account
    with pytest.raises(LiveError, match="DU1234567 trades daily already"):
        trade.check_free(settings.data_root, "other", "DU1234567")
    trade.check_free(settings.data_root, "other", "DU7654321")


def test_a_node_that_sends_does_it_once_before_the_open(desk, broker):
    desk.trader(send=True)
    _state, detail = desk.evening(D0)
    assert "sent 1 orders to DU1234567 for the 2024-12-03 open" in detail and broker.connects == [True]
    assert json.loads((desk.root / "live" / "daily" / "sent" / "2024-12-03.json").read_text())["by"] == "node"
    desk.evening(D0)
    assert len(broker.sent) == 1                                    # the same evening again: not twice
    desk.fill(D1, 2, 99.5)
    _state, detail = desk.evening(D1, now=datetime(2024, 12, 4, 15, 0, tzinfo=UTC))      # it woke after D2's open
    assert "orders for the 2024-12-04 open not sent" in detail and "has passed" in detail and len(broker.sent) == 1
    assert desk.day(D1)["positions"][0]["quantity"] == 2.0          # the day itself is traded


# -- The node and the command --

def test_a_live_node_ticks_in_its_own_folder(settings, daily, cut, broker, monkeypatch):
    monkeypatch.setenv("QUANTLAB_DATA", str(settings.data_root))
    days = iter([D0, D1])
    monkeypatch.setattr(node, "Store", lambda root: cut(next(days)))
    monkeypatch.setattr(node.mirror, "ensure_fresh", lambda settings, log=None: None)
    clock, n, real = [0.0], [0], node.tick

    def counted(s, name, trader):
        n[0] += 1
        if n[0] >= 2:
            (node.folder(settings, name, trade.KIND) / "stop").touch()
        return real(s, name, trader)
    monkeypatch.setattr(node, "tick", counted)
    node.run(settings, "daily", every=120, sleep=lambda s: clock.__setitem__(0, clock[0] + s), clock=lambda: clock[0], kind=trade.KIND)
    folder = settings.data_root / "live" / "daily"
    assert (folder / "report.html").is_file() and "daily: live trading" in (folder / "report.html").read_text()
    assert node.status(settings, "daily", kind=trade.KIND) == node.STOPPED and node.status(settings, "daily") == node.NEVER
    assert [r["day"] for r in paper.read_days(settings.data_root, "daily", "a1", trade.KIND)["days"]] == ["2024-12-02", "2024-12-03"]
    assert node.nodes(settings, trade.KIND) == ["daily"] and node.nodes(settings) == []
    log = (folder / "node.log").read_text()
    assert log.count("  done: live/daily/a1/") == 2 and log.rstrip().endswith("node stopped")


def test_a_node_waits_when_the_gateway_is_closed(settings, daily, cut, monkeypatch):
    def closed(settings, send=False):
        raise LiveError("can't reach IB Gateway at 127.0.0.1:4002 (ConnectionRefusedError)", fix="open IB Gateway")
    monkeypatch.setattr(trade, "connect", closed)
    monkeypatch.setattr(node, "Store", lambda root: cut(D0))
    monkeypatch.setattr(node.mirror, "ensure_fresh", lambda settings, log=None: None)
    clock, n, real = [0.0], [0], node.tick

    def counted(s, name, trader):
        n[0] += 1
        if n[0] >= 2:
            (node.folder(settings, name, trade.KIND) / "stop").touch()
        return real(s, name, trader)
    monkeypatch.setattr(node, "tick", counted)
    node.run(settings, "daily", every=120, sleep=lambda s: clock.__setitem__(0, clock[0] + s), clock=lambda: clock[0], kind=trade.KIND)
    log = (settings.data_root / "live" / "daily" / "node.log").read_text()
    assert log.count("can't reach IB Gateway") == 2 and "tried again at the next wake-up" in log and "Traceback" not in log
    assert node.status(settings, "daily", kind=trade.KIND) == node.STOPPED          # not failed: it was asked to stop


@pytest.fixture
def cli(settings, monkeypatch):
    monkeypatch.setenv("QUANTLAB_DATA", str(settings.data_root))
    monkeypatch.setenv("QUANTLAB_IB_ACCOUNT", "DU1234567")


def test_ql_live_check(cli, broker, capsys):
    broker.real = ibkr.RealAccount("DU1234567", 260_000.0, 250_000.0, [stock("SPY", 10)])
    assert main(["live", "check"]) == 0
    out = capsys.readouterr().out
    assert "IB Gateway is reachable: DU1234567" in out and "$260,000" in out and "SPY" in out and broker.connects == [False]


def test_ql_live_send_asks_first(cli, desk, broker, settings, monkeypatch, capsys):
    desk.evening(D0)
    node._write_state(settings, "daily", trade.KIND, pid=None)                  # its node, stopped
    monkeypatch.setattr(trade, "_now", lambda: EVENING[D0])
    monkeypatch.setattr(live_cli, "confirm", lambda question: None)             # no terminal
    assert main(["live", "send", "daily"]) == 2 and broker.sent == []
    monkeypatch.setattr(live_cli, "confirm", lambda question: False)
    assert main(["live", "send", "daily"]) == 1 and broker.sent == []
    out = capsys.readouterr().out
    assert "daily: 1 orders for the 2024-12-03 open" in out and "not sent" in out and "BUY" in out
    asked = []
    broker.note = NOT_YET                                                       # what IBKR says of an order before the open
    monkeypatch.setattr(live_cli, "confirm", lambda question: asked.append(question) or True)
    assert main(["live", "send", "daily"]) == 0 and len(broker.sent) == 1 and broker.connects[-1] is True
    assert "Send 1 market-on-open orders to DU1234567 for the 2024-12-03 open?" in asked[0]
    out = capsys.readouterr().out
    assert "Sent 1 orders to DU1234567" in out and "not accepted" not in out and "ERROR" not in out
    assert "IBKR says" in out and "1 orders: Warning: Your order will not be placed at the exchange until" in out
    sent = json.loads(trade.sent_path(settings.data_root, "daily", date(2024, 12, 3)).read_text(encoding="utf-8"))["orders"]
    assert [(o["status"], o["error"], o["note"]) for o in sent] == [("PreSubmitted", None, NOT_YET)]
    assert main(["live", "send", "daily"]) == 1                                 # a second time: refused before asking
    assert "were sent already" in capsys.readouterr().err and len(asked) == 1
    assert main(["live", "list"]) == 0
    assert "1 for 2024-12-03: sent" in capsys.readouterr().out


def test_ql_live_start(cli, daily, broker, settings, monkeypatch, capsys):
    spawned = []

    def fake_spawn(s, name, every, kind="paper", send=False):
        spawned.append((name, every, kind, send))
        node._write_state(s, name, kind, pid=None, last_result={"state": "done", "detail": "1 day written", "latest": "2024-12-02"})
        return 4242
    monkeypatch.setattr(node, "spawn", fake_spawn)
    monkeypatch.setattr(node, "status", lambda *a, **k: node.RUNNING if spawned else node.NEVER)
    assert main(["live", "start", "daily", "--every", "5m"]) == 0
    out = capsys.readouterr().out
    assert spawned == [("daily", 300, "live", False)] and "Live node started for daily" in out
    assert "orders wait for ql live send" in out and "uv run ql live send daily" in out
    spawned.clear()
    monkeypatch.setattr(live_cli, "confirm", lambda question: None)             # --send asks, and there is no terminal
    assert main(["live", "start", "daily", "--send"]) == 2 and spawned == []
    monkeypatch.setattr(live_cli, "confirm", lambda question: True)
    assert main(["live", "start", "daily", "--send"]) == 0 and spawned == [("daily", 600, "live", True)]
    assert "sends the orders itself" in capsys.readouterr().out


def test_ql_live_start_needs_a_paper_account_at_the_gateway(cli, daily, monkeypatch, capsys):
    monkeypatch.setenv("QUANTLAB_IB_ACCOUNT", "U1234567")
    monkeypatch.setattr(node, "spawn", lambda *a, **k: pytest.fail("a node was started"))
    assert main(["live", "start", "daily"]) == 1
    assert "not an IBKR paper account" in capsys.readouterr().err
