"""Warm-up (set_warm_up, 2026-12-20, as in QC): the days before the start run as usual except trading, then on_warmup_finished."""
import csv
from datetime import date, timedelta

from quantlab.data import calendar as cal

START, END = date(2024, 3, 4), date(2024, 3, 8)

WARM = """
class Warm(Algorithm):
    def initialize(self):
        self.spy = self.add_equity("SPY").symbol
        self.set_warm_up(PERIOD)
        self.rec, self.events = [], []
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(9, 0), self.morning)

    def morning(self):
        self.rec.append(["09:00", str(self.time.date()), self.is_warming_up])
        self.market_order(self.spy, 1)

    def on_data(self, data):
        self.rec.append(["on_data", str(self.time.date()), self.is_warming_up])

    def on_warmup_finished(self):
        self.rec.append(["finished", str(self.time), self.is_warming_up])

    def on_order_event(self, e):
        self.events.append([str(self.time.date()), e.status.name, e.message])

    def on_end_of_algorithm(self):
        orders = [str(o.time.date()) for o in self.transactions.get_orders()]
        self.object_store.save("rec.json", json.dumps({"rec": self.rec, "events": self.events, "orders": orders}))
"""


def _equity_days(out) -> list[str]:
    with open(out.run_dir / "equity.csv", encoding="utf-8") as f:
        return [r["day"] for r in csv.DictReader(f)]


def test_warm_up_runs_the_days_before_the_start_without_trading(runner):
    r, out = runner(WARM.replace("PERIOD", "5"), START, END)
    assert r.status == "completed", r.error
    got = out.json("rec.json")
    warm = [str(d) for d in cal.sessions_between(START - timedelta(days=20), cal.prev_session(START))[-5:]]
    days = [str(d) for d in cal.sessions_between(START, END)]
    # scheduled events and on_data ran on the 5 trading days before the start, with is_warming_up True
    assert [x[1] for x in got["rec"] if x[0] == "09:00" and x[2]] == warm
    assert [x[1] for x in got["rec"] if x[0] == "on_data" and x[2]] == warm
    assert ["finished", f"{START} 00:00:00", False] in got["rec"]
    assert [x[1] for x in got["rec"] if x[0] == "09:00" and not x[2]] == days
    # orders while warming up: refused, told to the strategy, not kept, said once in the log
    refused = [e for e in got["events"] if e[1] == "INVALID"]
    assert [e[0] for e in refused] == warm
    assert all("not allowed during warm up" in e[2] for e in refused)
    assert got["orders"] == days
    assert out.log().count("placed or canceled an order while warming up") == 1
    assert f"warming up on 5 trading days, {warm[0]} to {warm[-1]}" in out.log()
    # the account starts at the start: no equity, fills or statistics from the warm-up
    assert _equity_days(out)[0] == str(START)
    assert {e[0] for e in got["events"] if e[1] == "FILLED"} <= set(days)


def test_warm_up_by_time_span(runner):
    r, out = runner(WARM.replace("PERIOD", "timedelta(days=7)"), START, END)
    assert r.status == "completed", r.error
    warm = [x[1] for x in out.json("rec.json")["rec"] if x[0] == "09:00" and x[2]]
    assert warm == [str(d) for d in cal.sessions_between(START - timedelta(days=7), cal.prev_session(START))]


NONE = """
class NoWarm(Algorithm):
    def initialize(self):
        self.add_equity("SPY")
    def on_warmup_finished(self):
        self.object_store.save("done.json", json.dumps([str(self.time), self.is_warming_up]))
"""


def test_on_warmup_finished_runs_without_a_warm_up(runner):
    r, out = runner(NONE, START, END)
    assert r.status == "completed", r.error
    assert out.json("done.json") == [f"{START} 00:00:00", False]


LATE = """
class Late(Algorithm):
    def initialize(self):
        self.add_equity("SPY")
    def on_data(self, data):
        self.set_warm_up(5)
"""


def test_set_warm_up_only_in_initialize(runner):
    r, _ = runner(LATE, START, END)
    assert r.status == "failed"
    assert "only in initialize" in r.error


def test_set_warm_up_checks_its_period(runner):
    for bad, word in (("0", "at least one day"), ('"5"', "number of trading days or a timedelta"),
                      ("True", "number of trading days or a timedelta")):
        r, _ = runner(WARM.replace("PERIOD", bad), START, END)
        assert r.status == "failed" and word in r.error, (bad, r.error)


LIVE = """
class LiveWarm(Algorithm):
    def initialize(self):
        self.spy = self.add_equity("SPY").symbol
        self.set_warm_up(3)
        self.bars = []
    def on_data(self, data):
        self.bars.append([str(self.time.date()), str(data.bars[self.spy].end_time.date()), self.is_warming_up])
    def on_end_of_algorithm(self):
        self.object_store.save("bars.json", json.dumps(self.bars))
"""


def test_live_day_feeds_each_bar_once(runner):
    """A live day D the data does not reach gets D-1's bar at its close, so the warm-up stops a day earlier."""
    last = date(2024, 12, 31)                                   # the fake data's last day
    d = cal.next_session(last)
    r, out = runner(LIVE, d, d, live_mode=True)
    assert r.status == "completed", r.error
    bars = out.json("bars.json")
    before = cal.prev_session(last)
    assert bars == [[str(cal.prev_session(before)), str(cal.prev_session(before)), True],
                    [str(before), str(before), True],
                    [str(d), str(last), False]]
    assert f"warm-up stops at {before}" in out.log()
