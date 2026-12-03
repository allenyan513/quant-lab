"""Timeline and point-in-time correctness: order of events, which day each event can see, truncation test, single-day run."""
import filecmp
import json
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from quantlab.contracts.schemas import TABLES
from quantlab.data import calendar as cal
from quantlab.data.store import Store
from quantlab.testing import cases as K

RECORDER = """
class Recorder(QCAlgorithm):
    def initialize(self):
        self.rec = []
        self.spy = self.add_equity("SPY").symbol
        self.add_universe(self.select)
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(9, 0), lambda: self.mark("09:00"))
        self.schedule.on(self.date_rules.every_day(), self.time_rules.after_market_open(self.spy, 30),
                         lambda: self.mark("intraday"))
        self.schedule.on(self.date_rules.every_day(), self.time_rules.after_market_close(self.spy, 10),
                         lambda: self.mark("after_close"))
        self.schedule.on(self.date_rules.every_day(), self.time_rules.midnight, lambda: self.mark("midnight"))

    def last(self):
        h = self.history(self.spy, 3)
        return str(h.index.get_level_values("time")[-1].date()) if not h.empty else None

    def mark(self, name, extra=None):
        self.rec.append([name, str(self.time), self.last(), self.securities[self.spy].price, extra])

    def select(self, fundamental):
        self.mark("select", len(fundamental))
        return [f.symbol for f in fundamental if f.symbol.value in ("C030", "C031")]

    def on_securities_changed(self, changes):
        self.mark("changed", sorted(s.symbol.value for s in changes.added_securities))

    def on_data(self, data):
        self.mark("on_data", sorted(s.value for s in data.keys()))

    def on_end_of_day(self, symbol):
        self.mark("eod", symbol.value)

    def on_end_of_algorithm(self):
        self.mark("end")
        self.object_store.save("rec.json", json.dumps(self.rec))
"""


def test_order_and_visibility(runner):
    start, end = date(2024, 11, 27), date(2024, 12, 2)          # Thanksgiving (market closed) in the middle and the half-day the next day
    r, out = runner(RECORDER, start, end)
    assert r.status == "completed", r.error
    rec = out.json("rec.json")
    days = cal.sessions_between(start, end)
    assert [d.isoformat() for d in days] == ["2024-11-27", "2024-11-29", "2024-12-02"]
    by_day = {}
    for name, at, last, _price, extra in rec[:-1]:
        by_day.setdefault(at[:10], []).append((name, at[11:], last, extra))
    for d in days:
        prev = cal.prev_session(d).isoformat()
        rows = by_day[d.isoformat()]
        names = [r[0] for r in rows]
        expect = ["select", "changed", "midnight", "09:00", "intraday", "on_data", "after_close", "eod", "eod", "eod"]
        if d != days[0]:
            expect.remove("changed")                               # the pool changes only on the first day
        assert names == expect, (d, names)
        close = "13:00:00" if d == date(2024, 11, 29) else "16:00:00"
        times = {n: t for n, t, _, _ in rows}
        assert times["select"] == "00:00:00" and times["09:00"] == "09:00:00" and times["intraday"] == "10:00:00"
        assert times["on_data"] == close
        assert times["after_close"] == ("13:10:00" if close == "13:00:00" else "16:10:00")
        for n, _, last, _ in rows:
            # before the close (selection, before the open, intraday) the current day is not visible; from on_data on it is
            assert last == (prev if n in ("select", "changed", "midnight", "09:00", "intraday") else d.isoformat()), (d, n, last)
        on_data = next(r for r in rows if r[0] == "on_data")
        assert on_data[3] == ["C030", "C031", "SPY"]           # the slice has exactly the subscribed securities
    assert rec[-1][0] == "end" and rec[-1][1] == "2024-12-02 23:59:00"


def test_prices_seen_at_open_are_previous_close(runner, portal):
    _r, out = runner(RECORDER, date(2024, 3, 4), date(2024, 3, 5))
    rec = out.json("rec.json")
    raw = portal.prices([K.SPY], ("close",), first=date(2024, 3, 1), last=date(2024, 3, 5), adjust="raw")["close"]
    raw = raw.droplevel("sid")
    nine = [x for x in rec if x[0] == "09:00"]
    assert nine[0][3] == float(raw[pd.Timestamp("2024-03-01")])      # March 4, 09:00: the previous trading day's close
    on_data = [x for x in rec if x[0] == "on_data"]
    assert on_data[0][3] == float(raw[pd.Timestamp("2024-03-04")])   # 16:00: that day's close


# -- Truncation test: data that ends at X versus longer data; every product of a run up to X is byte-identical --

PROBE = """
class Probe(QCAlgorithm):
    def initialize(self):
        self.syms = [self.add_equity(t).symbol for t in ("SPY", "C030", "XYZ.B", "NEWN")]
        self.add_universe(self.select)
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(9, 0), self.probe)

    def select(self, fundamental):
        keep = sorted(fundamental, key=lambda f: -f.dollar_volume)[:10]
        return [f.symbol for f in keep]

    def probe(self):
        d = str(self.time.date())
        h = self.history(self.syms, 3)
        hr = self.history(self.syms, timedelta(days=10), Resolution.DAILY,
                          data_normalization_mode=DataNormalizationMode.RAW)
        funds = self.fundamentals([self.symbol(f"C0{k}") for k in range(23, 40)] + self.syms)
        rows = []
        for f in funds:
            if f is None:
                rows.append(None)
                continue
            fs = f.financial_statements
            rows.append([f.symbol.value, f.price, f.market_cap, fs.income_statement.net_income.twelve_months,
                         fs.balance_sheet.invested_capital.value, str(fs.file_date),
                         f.valuation_ratios.earning_yield, f.security_reference.is_primary_share])
        x = self.features(names=["roic"])
        body = {"h": h.round(8).reset_index().astype(str).values.tolist(),
                "hr": hr.round(8).reset_index().astype(str).values.tolist(),
                "f": rows, "x": x[["roic", "date"]].reset_index().astype(str).values.tolist(),
                "sec": sorted(s.value for s in self.securities.keys())}
        self.object_store.save(f"probe/{d}.json", json.dumps(body, sort_keys=True, default=str))
        self.log(f"{d} {len(rows)} {self.securities[self.syms[0]].price}")
        self.plot("price", "SPY", self.securities[self.syms[0]].price)

    def on_data(self, data):
        self.log(f"on_data {len(data)}")
"""


def truncate(store: Store, root: Path, x: date) -> Store:
    """Data that ends at the close of x: each table keeps only rows with known_date <= x (the calendar keeps only date <= x). The test builds data with Store, not through the algorithm."""
    new = Store.init(root)
    txn = new.begin("truncate")
    for t in store.tables():
        df = store.read(t)
        if "known_date" in TABLES[t].columns:
            df = df[df["known_date"] <= pd.Timestamp(x)]
        else:
            df = df[df["date"] <= pd.Timestamp(x)]
        txn.write(t, df.reset_index(drop=True))
    txn.commit()
    return Store(root)


def _files(d: Path) -> list[str]:
    return sorted(p.relative_to(d).as_posix() for p in d.rglob("*") if p.is_file())


@pytest.mark.guard
def test_truncation(runner, store, tmp_path):
    x = date(2023, 4, 10)                         # LATE_FILER's late-reported period has just become known; DELISTED is still there
    short = truncate(store, tmp_path / "short", x)
    assert DataPortalLike(short).last == x
    project = runner.project(PROBE, name="probe")
    start = date(2023, 2, 27)
    full_r, full = runner.run(project, start, x, tag="full")
    short_r, cut = runner.run(project, start, x, store=short, tag="short")
    assert full_r.status == short_r.status == "completed", (full_r.error, short_r.error)
    a, b = full.run_dir, cut.run_dir
    files = [f for f in _files(a) if f != "run.json"]
    assert files == [f for f in _files(b) if f != "run.json"]
    assert any(f.startswith("objects/probe/") for f in files) and "log.txt" in files and "charts/price.json" in files
    diff = [f for f in files if not filecmp.cmp(a / f, b / f, shallow=False)]
    assert diff == []


class DataPortalLike:
    def __init__(self, store):
        from quantlab.data.portal import DataPortal
        self.last = DataPortal(store).visible_through


# -- Single-day run: the data does not have D yet --

LIVE = """
class Live(QCAlgorithm):
    def initialize(self):
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(9, 0), self.morning)

    def morning(self):
        h = self.history(self.spy, 2)
        self.object_store.save("seen.json", json.dumps({"time": str(self.time), "live": self.live_mode,
            "last": str(h.index.get_level_values("time")[-1])}))

    def on_data(self, data):
        bar = data.bars[self.spy]
        self.object_store.save("on_data.json", json.dumps({"time": str(self.time), "bar_end": str(bar.end_time)}))

    def on_end_of_day(self, symbol):
        raise RuntimeError("data has no D, on_end_of_day must not be called")
"""


def test_live_day_after_data(runner, store):
    d = cal.next_session(date(2024, 12, 31))       # the next trading day after the fake data's last day
    r, out = runner(LIVE, d, d, live_mode=True)
    assert r.status == "completed", r.error
    seen = out.json("seen.json")
    assert seen == {"time": f"{d} 09:00:00", "live": True, "last": "2024-12-31 16:00:00"}
    # D has no bar yet: on_data gets the last one (D-1's), on_end_of_day is skipped
    assert out.json("on_data.json") == {"time": f"{d} 16:00:00", "bar_end": "2024-12-31 16:00:00"}
    assert "on_data runs with 2024-12-31's bar and on_end_of_day is skipped" in out.log()
    assert out.run_json()["kind"] == "live"


def test_live_day_with_stale_data_skips_on_data(runner):
    d = cal.next_session(cal.next_session(date(2024, 12, 31)))   # the data is a day behind: no bar is fresh enough
    r, out = runner(LIVE, d, d, live_mode=True)
    assert r.status == "completed", r.error
    assert not (out.objects / "on_data.json").exists()
    assert "on_data and on_end_of_day are skipped" in out.log()


ALPHA = """
class Rising(AlphaModel):
    def update(self, algorithm, data):
        return [Insight.price(s, timedelta(days=5), InsightDirection.UP, magnitude=1.0) for s in data.bars]


class Framework(QCAlgorithm):
    def initialize(self):
        self.add_equity("SPY")
        self.set_alpha(Rising())
"""


def test_a_set_alpha_strategy_emits_on_a_live_day(runner):
    """The four-step framework steps in on_data: on a live day it runs with D-1's bar, so the day has insights."""
    d = cal.next_session(date(2024, 12, 31))
    r, out = runner(ALPHA, d, d, live_mode=True)
    assert r.status == "completed", r.error
    day = json.loads((out.run_dir / "insights" / f"{d}.json").read_text())
    assert {i["symbol"] for i in day["insights"]} == {"SPY"}


START = """
class Start(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2023, 3, 1)
        self.set_end_date(2023, 3, 3)
        spy = self.add_equity("SPY").symbol
        h = self.history(spy, 1)
        self.object_store.save("init.json", json.dumps({"time": str(self.time),
                                                        "last": str(h.index.get_level_values("time")[-1])}))
"""


def test_initialize_reads_data_as_of_the_start(runner):
    """Dates from the code: once set_start_date is called, initialize sees only what was known before the start
    (it used to run with the clock at the end of the data)."""
    r, out = runner(START, None, None)
    assert r.status == "completed", r.error
    assert out.json("init.json") == {"time": "2023-03-01 00:00:00", "last": "2023-02-28 16:00:00"}


def test_reading_before_set_start_date_says_so(runner):
    code = """
class Early(QCAlgorithm):
    def initialize(self):
        self.add_equity("SPY")
        self.set_start_date(2023, 3, 1)
"""
    r, _ = runner(code, None, None)
    assert r.status == "failed"
    assert "before set_start_date" in r.error


def test_no_events_day_does_not_touch_data(runner, monkeypatch):
    """Days with no events do not touch the DataPortal."""
    from quantlab.data import portal as portal_mod
    calls = []
    real = portal_mod.DataPortal.at
    monkeypatch.setattr(portal_mod.DataPortal, "at", lambda self, t: calls.append(t) or real(self, t))
    code = """
class Monthly(QCAlgorithm):
    def initialize(self):
        self.schedule.on(self.date_rules.month_start(), self.time_rules.at(9, 0), self.go)
    def go(self):
        self.log(str(self.history(self.symbol("SPY"), 1).shape))
"""
    r, _ = runner(code, date(2024, 1, 1), date(2024, 3, 31))
    assert r.status == "completed", r.error
    assert {c.date() for c in calls} <= {date(2024, 1, 2), date(2024, 2, 1), date(2024, 3, 1), date(2024, 1, 1),
                                          date(2024, 3, 28)}


def test_a_ticker_listed_after_the_start_is_still_found(runner):
    """The fake data starts in 2020: SPY has no security on 2015-01-01, so initialize takes it from the end of the data
    (identity only) and its prices come once they exist."""
    code = """
class Early(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2015, 1, 1)
        self.set_end_date(2020, 1, 10)
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.on(2020, 1, 9), self.time_rules.at(9, 0), self.look)

    def look(self):
        self.object_store.save("seen.json", json.dumps({"symbol": str(self.spy), "bars": len(self.history(self.spy, 3))}))
"""
    r, out = runner(code, None, None)
    assert r.status == "completed", r.error
    assert out.json("seen.json") == {"symbol": "SPY", "bars": 3}
    assert "no security has the ticker SPY on 2015-01-01" in out.log()


def test_an_order_during_market_hours_says_when_it_fills(runner):
    """Daily data: an order placed at 10:00 fills at the next open. The log says so once per event; orders before the open and at
    the close say nothing."""
    code = """
class Intraday(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2024, 1, 2)
        self.set_end_date(2024, 1, 5)
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(9, 0), self.early)
        self.schedule.on(self.date_rules.every_day(), self.time_rules.after_market_open(self.spy, 30), self.late)

    def early(self):
        self.market_order(self.spy, 1)

    def late(self):
        self.market_order(self.spy, 1)

    def on_data(self, data):
        self.market_order(self.spy, 1)
"""
    r, out = runner(code, None, None)
    assert r.status == "completed", r.error
    said = [line for line in out.log().splitlines() if "during market hours" in line]
    assert len(said) == 1 and "10:00" in said[0] and "next trading day's open" in said[0]
