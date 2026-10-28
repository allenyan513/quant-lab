"""The daily IBKR loop (qf/live/daily.py) on the made-up market of
test_engine.py and a fake broker: no Gateway, no FMP."""

from datetime import datetime

import numpy as np
import pandas as pd
import pytest

from qf.data.context import Context
from qf.live import daily
from qf.live.ibkr import ET, Broker, ib_symbol, parse_hours
from qf.strategy import Schedule, Strategy
from strategies.reversal_daily import ReversalDaily
from test_engine import DAYS, RET, world


@pytest.fixture(autouse=True)
def one_order_may_be_the_whole_sleeve(monkeypatch):
    """The test strategies hold two companies; the real cap (a quarter) is for ten."""
    monkeypatch.setattr(daily, "MAX_ORDER", 1.0)


class Hold(Strategy):
    name = "hold"
    schedule = Schedule.daily()
    params = {"weights": {"A": 0.5, "B": 0.5}}

    def decide(self, ctx):
        return pd.Series(self.params["weights"], dtype=float)


def sessions(days=DAYS):
    return [{"date": d, "open": datetime(d.year, d.month, d.day, 9, 30, tzinfo=ET),
             "close": datetime(d.year, d.month, d.day, 16, 0, tzinfo=ET)} for d in days]


class FakeBroker(Broker):
    def __init__(self, account="DU1234567"):
        self.account = account
        self.pos: dict[str, float] = {}
        self.placed: list[dict] = []
        self.executions: list[dict] = []

    def summary(self):
        return {"account": self.account, "net_liquidation": 1e6, "available_funds": 9e5}

    def positions(self):
        return dict(self.pos)

    def contract(self, ticker):
        return {"ticker": ticker, "symbol": ib_symbol(ticker), "con_id": 1000 + ord(ticker[0]), "exchange": "NYSE"}

    def sessions(self):
        return sessions()

    def orders(self, ref_prefix):                      # open orders only, as IBKR
        return [o for o in self.placed if o["ref"].startswith(ref_prefix) and o["status"] != "Filled"]

    def fills(self, ref_prefix):
        return [f for f in self.executions if f["ref"].startswith(ref_prefix)]

    def place(self, order, ref, order_type):
        o = {"order_id": len(self.placed) + 1, "ref": ref, "con_id": order["con_id"], "symbol": ib_symbol(order["ticker"]),
             "side": order["side"], "shares": order["shares"], "type": order_type, "status": "PreSubmitted",
             "filled": 0.0, "avg_price": 0.0}
        self.placed.append(o)
        return {"order_id": o["order_id"], "status": o["status"], "errors": []}

    def fill_all(self, close: dict, day: str):
        for o in self.placed:
            if o["status"] != "PreSubmitted":
                continue
            q = o["shares"] * (1 if o["side"] == "BUY" else -1)
            px = close[o["symbol"]]
            self.pos[o["symbol"]] = self.pos.get(o["symbol"], 0) + q
            self.executions.append({"exec_id": f"e{len(self.executions)}", "time": f"{day}T16:00:00-05:00",
                                    "ref": o["ref"], "con_id": o["con_id"], "symbol": o["symbol"], "shares": q,
                                    "price": px, "commission": 1.0})
            o.update(status="Filled", filled=o["shares"], avg_price=px)


def market(tmp_path):
    d = world(tmp_path)
    lst = pd.DataFrame({"sid": list(RET), "month": pd.Period("2024-01", "M"),
                        "month_end": pd.Timestamp("2024-01-31"), "ticker": list(RET)})
    return d.replace(listings=lst)


def at(day: str, hh: int, mm: int = 0) -> datetime:
    d = pd.Timestamp(day)
    return datetime(d.year, d.month, d.day, hh, mm, tzinfo=ET)


def close_of(data, day: str) -> dict:
    return data.matrix("adj_close").loc[pd.Timestamp(day)].to_dict()


def setup(tmp_path, broker=None, strategy=None):
    data, broker = market(tmp_path), broker or FakeBroker()
    book = daily.Book("hold", root=tmp_path / "ib")
    book.register(strategy or Hold(), 100_000, broker.account)
    return data, broker, book


def test_a_decision_is_sized_to_the_sleeve_and_waits_for_the_next_session(tmp_path):
    data, broker, book = setup(tmp_path)
    o = daily.decide(book, Hold(), data, pd.Timestamp("2024-01-31"), sessions())
    assert o["status"] == "proposed" and o["fill_session"] == "2024-02-01" and o["ref"] == "hold:2024-01-31"
    close = close_of(data, "2024-01-31")
    assert {x["ticker"]: x["shares"] for x in o["orders"]} == {t: int(50_000 // close[t]) for t in ("A", "B")}
    assert all(x["side"] == "BUY" for x in o["orders"])


def test_submit_needs_every_check_then_sends_once(tmp_path):
    data, broker, book = setup(tmp_path)
    daily.decide(book, Hold(), data, pd.Timestamp("2024-01-31"), sessions())
    with pytest.raises(RuntimeError, match="还没到成交日：只能在 2024-02-01 当天、15:45 ET 之前"):
        daily.submit(book, broker, "test", now=at("2024-01-31", 17))   # the decision day itself is too early
    with pytest.raises(RuntimeError, match="已经过了截止时间 2024-02-01 15:45 ET"):
        daily.submit(book, broker, "test", now=at("2024-02-01", 15, 50))
    ok = {c["check"]: c for c in daily.checks(book, broker, book.latest_orders(), at("2024-02-01", 10))}
    assert ok["成交日"]["ok"] and ok["成交日"]["detail"].startswith("今天就是成交日，15:45 ET 截止")
    with pytest.raises(RuntimeError, match="刷新页面"):            # the page showed other orders
        daily.submit(book, broker, "test", now=at("2024-02-01", 10), ref="hold:2024-01-30")
    o = daily.submit(book, broker, "test", now=at("2024-02-01", 10))
    assert o["status"] == "submitted" and len(broker.placed) == 2
    assert {p["ref"] for p in broker.placed} == {"hold:2024-01-31"} and {p["type"] for p in broker.placed} == {"MOC"}
    with pytest.raises(RuntimeError, match="还没发过"):
        daily.submit(book, broker, "test", now=at("2024-02-01", 10, 5))
    assert len(broker.placed) == 2


def test_a_live_account_is_refused(tmp_path):
    data, broker, book = setup(tmp_path, FakeBroker("U7654321"))
    daily.decide(book, Hold(), data, pd.Timestamp("2024-01-31"), sessions())
    with pytest.raises(RuntimeError, match="模拟盘账户"):
        daily.submit(book, broker, "test", now=at("2024-02-01", 10))
    assert broker.placed == []


def test_fills_move_the_sleeve_once_and_the_next_decision_trades_the_difference(tmp_path):
    data, broker, book = setup(tmp_path)
    daily.decide(book, Hold(), data, pd.Timestamp("2024-01-31"), sessions())
    daily.submit(book, broker, "test", now=at("2024-02-01", 10))
    broker.fill_all(close_of(data, "2024-02-01"), "2024-02-01")
    broker.pos["NVDA"] = 800                                       # something else in the account
    s = daily.sync(book, broker)
    assert s["new_fills"] == 2 and book.latest_orders()["status"] == "done"
    assert daily.sync(book, broker)["new_fills"] == 0             # the same executions again: nothing
    state = book.load()
    spent = sum(f["shares"] * f["price"] + f["commission"] for f in broker.executions)
    assert state["cash"] == pytest.approx(100_000 - spent)
    assert state["shares"] == {"A": broker.pos["A"], "B": broker.pos["B"]}

    o = daily.decide(book, Hold(weights={"A": 1.0}), data, pd.Timestamp("2024-02-01"), sessions())
    sides = {x["ticker"]: x["side"] for x in o["orders"]}
    assert sides == {"B": "SELL", "A": "BUY"} and o["orders"][0]["side"] == "SELL"       # sells first
    assert next(x for x in o["orders"] if x["ticker"] == "B")["shares"] == state["shares"]["B"]
    marks = book.table("marks.csv")
    assert list(marks["date"]) == ["2024-01-31", "2024-02-01"]
    assert marks["nav"].iloc[-1] == pytest.approx(state["cash"] + sum(
        n * close_of(data, "2024-02-01")[t] for t, n in state["shares"].items()))


def test_small_rebalances_are_skipped_and_an_unsent_decision_expires(tmp_path, monkeypatch):
    monkeypatch.setattr(daily, "MIN_TRADE", 5_000.0)
    data, broker, book = setup(tmp_path)
    daily.decide(book, Hold(), data, pd.Timestamp("2024-01-31"), sessions())
    daily.submit(book, broker, "test", now=at("2024-02-01", 10))
    broker.fill_all(close_of(data, "2024-02-01"), "2024-02-01")
    daily.sync(book, broker)
    o = daily.decide(book, Hold(), data, pd.Timestamp("2024-02-01"), sessions())
    assert o["orders"] == []                                       # the same weights: B's drift is ~$2.5k
    daily.decide(book, Hold(), data, pd.Timestamp("2024-02-02"), sessions())
    assert book.orders("2024-02-01")["status"] == "expired"


def test_a_position_the_account_does_not_have_stops_submit(tmp_path):
    data, broker, book = setup(tmp_path)
    daily.decide(book, Hold(), data, pd.Timestamp("2024-01-31"), sessions())
    daily.submit(book, broker, "test", now=at("2024-02-01", 10))
    broker.fill_all(close_of(data, "2024-02-01"), "2024-02-01")
    daily.sync(book, broker)
    broker.pos["A"] -= 5                                           # sold by hand
    daily.decide(book, Hold(weights={"B": 1.0}), data, pd.Timestamp("2024-02-01"), sessions())
    failed = {c["check"] for c in daily.checks(book, broker, book.latest_orders(), at("2024-02-02", 10)) if not c["ok"]}
    assert failed == {"卖出不超过持仓", "账本对账"}


class FakeFmp:
    """historical-price-eod/dividend-adjusted from a table: date -> {ticker: close}."""

    def __init__(self, closes):
        self.closes = closes

    def get_many(self, endpoint, params):
        out = []
        for p in params:
            rows = [{"date": d, "adjOpen": c[p["symbol"]], "adjHigh": c[p["symbol"]], "adjLow": c[p["symbol"]],
                     "adjClose": c[p["symbol"]], "volume": 1e6}
                    for d, c in self.closes.items() if p["from"] <= d <= p["to"] and p["symbol"] in c]
            out.append(rows)
        return out


def test_new_sessions_are_spliced_on_with_the_update_rules(tmp_path):
    data = market(tmp_path)
    last = close_of(data, "2024-02-05")
    # A paid a dividend: FMP's whole A series is re-based by 0.99.
    fmp = FakeFmp({"2024-02-05": {"A": last["A"] * 0.99, "B": last["B"], "C": last["C"]},
                   "2024-02-06": {"A": last["A"] * 0.99 * 1.05, "B": last["B"] * 0.98, "C": last["C"]}})
    live = daily.live_data(data, ["A", "B", "C"], pd.Timestamp("2024-02-06"), fmp)
    assert live.calendar.last == pd.Timestamp("2024-02-06") and data.calendar.last == pd.Timestamp("2024-02-05")
    r = live.matrix("ret").loc[pd.Timestamp("2024-02-06")]
    assert r["A"] == pytest.approx(0.05) and r["B"] == pytest.approx(-0.02)
    a = live.matrix("adj_close")["A"]
    assert a.loc[pd.Timestamp("2024-02-02")] == pytest.approx(close_of(data, "2024-02-02")["A"] * 0.99)
    # A session with too few companies priced is not a session yet.
    thin = FakeFmp({"2024-02-05": last, "2024-02-06": {"A": last["A"]}})
    assert daily.live_data(data, ["A", "B", "C"], pd.Timestamp("2024-02-06"), thin).calendar.last == pd.Timestamp("2024-02-05")


def test_data_is_final_after_six_pm_eastern():
    assert daily.data_through(at("2026-10-27", 17, 59)) == pd.Timestamp("2026-10-26")
    assert daily.data_through(at("2026-10-27", 18, 0)) == pd.Timestamp("2026-10-27")


def test_liquid_hours_parse_closed_days():
    s = parse_hours("20261126:CLOSED;20261127:0930-20261127:1300;20261130:0930-20261130:1600", "US/Eastern")
    assert [x["date"] for x in s] == list(pd.to_datetime(["2026-11-26", "2026-11-27", "2026-11-30"]))
    assert s[0]["open"] is None and s[1]["close"].hour == 13
    assert daily.next_session(s, pd.Timestamp("2026-11-25"))["date"] == pd.Timestamp("2026-11-27")


def test_reversal_buys_the_biggest_fallers(tmp_path):
    ctx = Context(world(tmp_path), DAYS[-1])
    s = ReversalDaily(lookback=3, top=1, min_mcap=0).scores(ctx, ctx.universe())
    r = pd.DataFrame(RET, index=DAYS).iloc[-3:]
    assert s.idxmax() == ((1 + r).prod() - 1).idxmin()
    assert np.isnan(ReversalDaily(lookback=30, min_mcap=0).scores(ctx, ctx.universe())).all()



def test_the_page_runs_checks_and_submits_through_the_api(tmp_path, monkeypatch):
    from contextlib import nullcontext

    from fastapi.testclient import TestClient

    from qf.api.app import create_app
    broker = FakeBroker()
    broker.sessions = lambda: sessions(DAYS.append(pd.DatetimeIndex(["2024-02-06"])))
    monkeypatch.setattr(daily, "live_data", lambda data, sids, through, client: data)     # no FMP
    monkeypatch.setattr(daily, "now_et", lambda: at("2024-02-06", 10))
    app = create_app(data=market(tmp_path), web_dist=None, ledger_root=tmp_path / "ledger", ib_root=tmp_path / "ib",
                     ib_connect=lambda: nullcontext(broker))
    c = TestClient(app)
    assert [s["name"] for s in c.get("/api/ibkr-paper").json()["strategies"]] == ["reversal_daily"]
    assert "reversal_daily" not in [s["name"] for s in c.get("/api/shadow").json()["strategies"]]
    assert c.get("/api/ibkr-paper/reversal_daily").json()["registered"] is False

    job = c.post("/api/ibkr-paper/reversal_daily/run").json()
    done = app.state.jobs.wait(job["id"])
    assert done.status == "done", done.error
    assert done.result["decided"] == "2024-02-05" and done.result["fill_session"] == "2024-02-06"
    page = c.get("/api/ibkr-paper/reversal_daily").json()
    assert page["latest"]["status"] == "proposed" and page["latest"]["orders"][0]["ticker"] == "A"   # the one $10B+ name
    chk = c.get("/api/ibkr-paper/reversal_daily/checks").json()
    assert chk["connected"] and all(x["ok"] for x in chk["checks"]), chk["checks"]

    assert c.post("/api/ibkr-paper/reversal_daily/submit", json={"ref": "reversal_daily:2024-02-02"}).status_code == 409
    r = c.post("/api/ibkr-paper/reversal_daily/submit", json={"ref": chk["ref"]})
    assert r.status_code == 200 and r.json()["status"] == "submitted" and len(broker.placed) == 1
    again = c.post("/api/ibkr-paper/reversal_daily/submit", json={"ref": chk["ref"]})
    assert again.status_code == 409 and "还没发过" in again.json()["detail"]

    broker.fill_all({"A": 100.0}, "2024-02-06")
    assert c.post("/api/ibkr-paper/reversal_daily/sync").json()["new_fills"] == 1
    page = c.get("/api/ibkr-paper/reversal_daily").json()
    assert page["orders"][0]["status"] == "done" and page["fills"][0]["ticker"] == "A"


def test_an_unreviewed_price_spike_stops_the_order_until_a_person_judges_it(tmp_path, monkeypatch):
    from qf.data import spikes
    f = tmp_path / "price_reviews.csv"
    f.write_text("sid,ticker,date,verdict,reason\n")
    monkeypatch.setattr(spikes, "REVIEWS", f)
    data, broker, book = setup(tmp_path)
    p = data.table("prices_daily").copy()
    on = (p["sid"] == "A") & p["date"].isin(pd.to_datetime(["2024-01-30", "2024-01-31"]))
    p.loc[on, "ret"] = [-0.5, 0.9]                            # A: -50% on Jan 30, +90% on Jan 31
    data = data.replace(prices_daily=p)
    o = daily.decide(book, Hold(), data, pd.Timestamp("2024-01-31"), sessions())
    assert o["spikes"] == [{"sid": "A", "ticker": "A", "date": "2024-01-30", "ret": -0.5}]
    failed = {c["check"] for c in daily.checks(book, broker, o, at("2024-02-01", 10)) if not c["ok"]}
    assert failed == {"价格异常"}
    f.write_text("sid,ticker,date,verdict,reason\nA,A,2024-01-30,real,checked the news\n")
    assert all(c["ok"] for c in daily.checks(book, broker, o, at("2024-02-01", 10)))
