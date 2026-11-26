"""Universe: the selection result decides securities and slice; on_securities_changed; empty list;
the same Symbol before and after a ticker change; after delisting it no longer appears in the fundamental objects."""
from datetime import date

from quantlab.testing import cases as K

ROTATE = """
class Rotate(QCAlgorithm):
    def initialize(self):
        self.rec = {"changes": [], "slices": [], "securities": []}
        self.spy = self.add_equity("SPY").symbol
        self.universe_settings.schedule.on(self.date_rules.month_start())
        self.add_universe(self.select)

    def select(self, fundamental):
        want = {1: ("C030", "C031"), 2: ("C031", "C032"), 3: ()}[self.time.month]
        return [f.symbol for f in fundamental if f.symbol.value in want]

    def on_securities_changed(self, changes):
        self.rec["changes"].append([str(self.time.date()),
                                    sorted(s.symbol.value for s in changes.added_securities),
                                    sorted(s.symbol.value for s in changes.removed_securities)])

    def on_data(self, data):
        if self.time.day <= 3:
            self.rec["slices"].append([str(self.time.date()), sorted(s.value for s in data.keys())])
            self.rec["securities"].append(sorted(s.value for s in self.securities.keys()))

    def on_end_of_algorithm(self):
        self.object_store.save("rec.json", json.dumps(self.rec))
"""


def test_selection_drives_securities_and_slice(runner):
    r, out = runner(ROTATE, date(2024, 1, 2), date(2024, 3, 5))
    assert r.status == "completed", r.error
    rec = out.json("rec.json")
    assert rec["changes"] == [["2024-01-02", ["C030", "C031"], []],
                              ["2024-02-01", ["C032"], ["C030"]],
                              ["2024-03-01", [], ["C031", "C032"]]]
    by_day = dict((d, s) for d, s in rec["slices"])
    assert by_day["2024-01-02"] == ["C030", "C031", "SPY"]
    assert by_day["2024-02-01"] == ["C031", "C032", "SPY"]
    assert by_day["2024-03-01"] == ["SPY"]                          # returns an empty list: only what add_equity added is left
    for (_, s), sec in zip(rec["slices"], rec["securities"], strict=True):
        assert s == sec


def test_unchanged_keeps_members(runner):
    code = """
class Keep(QCAlgorithm):
    def initialize(self):
        self.n = 0
        self.add_universe(self.select)
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(10, 0), self.check)
        self.seen = []
    def select(self, fundamental):
        self.n += 1
        if self.n == 1:
            return [f.symbol for f in fundamental if f.symbol.value == "C040"]
        return Universe.UNCHANGED
    def check(self):
        self.seen.append(sorted(s.value for s in self.securities.keys()))
    def on_end_of_algorithm(self):
        self.object_store.save("seen.json", json.dumps(self.seen))
"""
    r, out = runner(code, date(2024, 1, 2), date(2024, 1, 5))
    assert r.status == "completed", r.error
    assert out.json("seen.json") == [["C040"]] * 4


RENAME = """
class Rename(QCAlgorithm):
    def initialize(self):
        self.first = None
        self.rec = []
        self.add_universe(self.select)
        self.universe_settings.schedule.on(self.date_rules.month_start())

    def select(self, fundamental):
        sids = {f.symbol.id.sid: f for f in fundamental}
        f = sids.get(RENAMED)
        g = sids.get(DELISTED)
        if f is not None:
            if self.first is None:
                self.first = f.symbol
            self.rec.append([str(self.time.date()), f.symbol.value, str(f.symbol.id), f.symbol == self.first,
                             hash(f.symbol) == hash(self.first), g is not None])
        return []

    def on_end_of_algorithm(self):
        self.object_store.save("rec.json", json.dumps(self.rec))
""".replace("RENAMED", str(K.RENAMED)).replace("DELISTED", str(K.DELISTED))


def test_renamed_is_same_symbol_and_delisted_disappears(runner):
    r, out = runner(RENAME, date(2021, 4, 1), date(2023, 9, 1))
    assert r.status == "completed", r.error
    rec = {d: rest for d, *rest in out.json("rec.json")}
    assert rec["2021-05-03"][:2] == [K.OLD_SYMBOL, f"QL{K.RENAMED}"]
    assert rec["2021-07-01"][:2] == ["NEWN", f"QL{K.RENAMED}"]            # ticker changes from June 1: the value changed, the identifier did not
    assert all(v[2] and v[3] for v in rec.values())                      # equal to the Symbol seen the first time, same hash
    assert rec["2023-06-01"][4] is True                                  # still there before delisting
    assert rec["2023-07-03"][4] is True                                  # on July 3 at 00:00 it sees June 30 (the last trading day)
    assert rec["2023-08-01"][4] is False                                 # no longer appears after delisting


def test_symbol_create_and_fundamentals_lookup(runner):
    code = """
class Lookup(QCAlgorithm):
    def initialize(self):
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(9, 0), self.go)
    def go(self):
        a = Symbol.create("XYZ.B", SecurityType.EQUITY, Market.USA)
        b = Symbol.create("NOPE", SecurityType.EQUITY, Market.USA)
        fa, fb = self.fundamentals([a, b])
        self.object_store.save("x.json", json.dumps([a.value, a.id.sid, b.id.sid, fa is not None, fb is None,
                                                     fa.symbol == a, self.fundamentals(a).symbol.value]))
"""
    r, out = runner(code, date(2024, 3, 1), date(2024, 3, 1))
    assert r.status == "completed", r.error
    assert out.json("x.json") == ["XYZ.B", K.CLASS_B, None, True, True, True, "XYZ.B"]
