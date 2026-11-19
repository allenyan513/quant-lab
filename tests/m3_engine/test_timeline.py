"""时间线和时点正确性（M3 文档 3.1 节、第 14 节）：事件的顺序、每个事件看得到哪一天、截断测试、单日运行。"""
import filecmp
from datetime import date
from pathlib import Path

import pandas as pd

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
                         lambda: self.mark("盘中"))
        self.schedule.on(self.date_rules.every_day(), self.time_rules.after_market_close(self.spy, 10),
                         lambda: self.mark("收盘后"))
        self.schedule.on(self.date_rules.every_day(), self.time_rules.midnight, lambda: self.mark("午夜"))

    def last(self):
        h = self.history(self.spy, 3)
        return str(h.index.get_level_values("time")[-1].date()) if not h.empty else None

    def mark(self, name, extra=None):
        self.rec.append([name, str(self.time), self.last(), self.securities[self.spy].price, extra])

    def select(self, fundamental):
        self.mark("选股", len(fundamental))
        return [f.symbol for f in fundamental if f.symbol.value in ("C030", "C031")]

    def on_securities_changed(self, changes):
        self.mark("变化", sorted(s.symbol.value for s in changes.added_securities))

    def on_data(self, data):
        self.mark("on_data", sorted(s.value for s in data.keys()))

    def on_end_of_day(self, symbol):
        self.mark("收盘结束", symbol.value)

    def on_end_of_algorithm(self):
        self.mark("结束")
        self.object_store.save("rec.json", json.dumps(self.rec))
"""


def test_order_and_visibility(runner):
    start, end = date(2024, 11, 27), date(2024, 12, 2)          # 中间有感恩节（休市）和第二天的半日市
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
        expect = ["选股", "变化", "午夜", "09:00", "盘中", "on_data", "收盘后", "收盘结束", "收盘结束", "收盘结束"]
        if d != days[0]:
            expect.remove("变化")                               # 股票池只在第一天有变化
        assert names == expect, (d, names)
        close = "13:00:00" if d == date(2024, 11, 29) else "16:00:00"
        times = {n: t for n, t, _, _ in rows}
        assert times["选股"] == "00:00:00" and times["09:00"] == "09:00:00" and times["盘中"] == "10:00:00"
        assert times["on_data"] == close
        assert times["收盘后"] == ("13:10:00" if close == "13:00:00" else "16:10:00")
        for n, _, last, _ in rows:
            # 收盘以前（选股、开盘前、盘中）看不到当天；on_data 及以后看得到
            assert last == (prev if n in ("选股", "变化", "午夜", "09:00", "盘中") else d.isoformat()), (d, n, last)
        on_data = next(r for r in rows if r[0] == "on_data")
        assert on_data[3] == ["C030", "C031", "SPY"]           # slice 里正好是订阅的证券
    assert rec[-1][0] == "结束" and rec[-1][1] == "2024-12-02 23:59:00"


def test_prices_seen_at_open_are_previous_close(runner, portal):
    r, out = runner(RECORDER, date(2024, 3, 4), date(2024, 3, 5))
    rec = out.json("rec.json")
    raw = portal.prices([K.SPY], ("close",), first=date(2024, 3, 1), last=date(2024, 3, 5), adjust="raw")["close"]
    raw = raw.droplevel("sid")
    nine = [x for x in rec if x[0] == "09:00"]
    assert nine[0][3] == float(raw[pd.Timestamp("2024-03-01")])      # 3 月 4 日 09:00：上一个交易日的收盘价
    on_data = [x for x in rec if x[0] == "on_data"]
    assert on_data[0][3] == float(raw[pd.Timestamp("2024-03-04")])   # 16:00：当天的收盘价


# —— 截断测试：数据只到 X 和数据更长，跑到 X 的全部产物逐字节相同 ——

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
        self.plot("价格", "SPY", self.securities[self.syms[0]].price)

    def on_data(self, data):
        self.log(f"on_data {len(data)}")
"""


def truncate(store: Store, root: Path, x: date) -> Store:
    """一份只到 x 收盘的数据：每张表只留 known_date <= x 的行（日历只留 date <= x）。测试里造数据用 Store，不经过算法。"""
    new = Store.init(root)
    txn = new.begin("截断")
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


def test_truncation(runner, store, tmp_path):
    x = date(2023, 4, 10)                         # LATE_FILER 晚报的那期刚可知；DELISTED 还在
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
    assert any(f.startswith("objects/probe/") for f in files) and "log.txt" in files and "charts/价格.json" in files
    diff = [f for f in files if not filecmp.cmp(a / f, b / f, shallow=False)]
    assert diff == []


class DataPortalLike:
    def __init__(self, store):
        from quantlab.data.portal import DataPortal
        self.last = DataPortal(store).visible_through


# —— 单日运行：数据里还没有 D ——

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
        raise RuntimeError("数据里没有 D，不该调 on_data")

    def on_end_of_day(self, symbol):
        raise RuntimeError("数据里没有 D，不该调 on_end_of_day")
"""


def test_live_day_after_data(runner, store):
    d = cal.next_session(date(2024, 12, 31))       # 假数据的最后一天之后的下一个交易日
    r, out = runner(LIVE, d, d, live_mode=True)
    assert r.status == "completed", r.error
    seen = out.json("seen.json")
    assert seen == {"time": f"{d} 09:00:00", "live": True, "last": "2024-12-31 16:00:00"}
    assert "跳过 on_data 和 on_end_of_day" in out.log()
    assert out.run_json()["kind"] == "live"


def test_no_events_day_does_not_touch_data(runner, monkeypatch):
    """没有事件的日子不碰 DataPortal（性能：M3 文档第 13 节）。"""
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
