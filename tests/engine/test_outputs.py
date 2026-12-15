"""Outputs and runs: object_store, run directory, unsupported interfaces, isolation, failures, command line."""
import json
import re
from datetime import date

import pytest

from quantlab import cli
from quantlab.core.errors import NotSupported
from quantlab.engine.objectstore import ObjectStore
from quantlab.engine.results import new_run_id

# —— object_store ——


def test_objectstore_unit(tmp_path):
    pub, run = tmp_path / "pub", tmp_path / "run"
    (pub / "a").mkdir(parents=True)
    (pub / "a" / "k.txt").write_text("shared-é")
    (pub / "only.txt").write_text("only in the shared directory")
    o = ObjectStore(run, [pub])
    assert o.read("a/k.txt") == "shared-é" and o.contains_key("only.txt")
    assert o.save("a/k.txt", "run-dir-é") and o.read("a/k.txt") == "run-dir-é"
    assert (pub / "a" / "k.txt").read_text() == "shared-é"               # the shared directory was not changed
    assert o.save("b.bin", b"\x00\x01") and o.read_bytes("b.bin") == b"\x00\x01"
    assert o.keys == ["a/k.txt", "b.bin", "only.txt"]
    assert o.delete("only.txt") and not o.contains_key("only.txt") and (pub / "only.txt").exists()
    assert o.get_file_path("new/x.json").startswith(str(run))
    with pytest.raises(KeyError):
        o.read("nope")
    with pytest.raises(ValueError):
        o.save("../escape", "x")


STORE_ALGO = """
class Keys(QCAlgorithm):
    def initialize(self):
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(9, 0), self.go)
    def go(self):
        self.object_store.save("shared/out.txt", "live" if self.live_mode else "backtest")
        self.object_store.save("seen.txt", self.object_store.read("shared/in.txt"))
"""


def test_objectstore_backtest_vs_live(runner, tmp_path):
    pub = tmp_path / "pub"
    (pub / "shared").mkdir(parents=True)
    (pub / "shared" / "in.txt").write_text("shared input")
    project = runner.project(STORE_ALGO)
    r, out = runner.run(project, date(2024, 3, 1), date(2024, 3, 1), objects_dir=pub)
    assert r.status == "completed", r.error
    assert (out.run_dir / "objects" / "shared" / "out.txt").read_text() == "backtest"
    assert (out.run_dir / "objects" / "seen.txt").read_text() == "shared input"     # read: run directory first, then the shared directory
    assert not (pub / "shared" / "out.txt").exists()                              # a backtest does not dirty the shared directory
    r, out = runner.run(project, date(2024, 3, 4), date(2024, 3, 4), objects_dir=pub, live_mode=True)
    assert r.status == "completed", r.error
    assert (pub / "shared" / "out.txt").read_text() == "live"                     # live_mode writes the shared directory directly


# -- Run directory --

RUN_DIR = """
class RunDir(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2001, 1, 1)
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.month_start(), self.time_rules.at(9, 0), self.go)
    def go(self):
        self.log("start")
        self.debug("debug")
        self.plot("chart1", "price", self.securities[self.spy].price)
        self.plot("chart1", "constant", 1)
        self.set_runtime_statistic("last", str(self.time.date()))
        self.notify.web("https://example.invalid/hook", "body", {"Authorization": "Bearer secret"})
"""


def test_run_dir_matches_k12(runner):
    r, out = runner(RUN_DIR, date(2024, 1, 1), date(2024, 3, 31), params={"x": "1"})
    assert r.status == "completed", r.error
    run = out.run_json()
    assert set(run) >= {"run_id", "kind", "name", "params", "start", "end", "code_version", "data_version", "where",
                        "status", "started_at", "finished_at", "statistics", "error"}
    assert run["status"] == "completed" and run["kind"] == "backtest" and run["params"] == {"x": "1"}
    assert run["start"] == "2024-01-01" and run["end"] == "2024-03-31" and run["where"] == "local"
    assert re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", run["finished_at"])
    assert run["statistics"]["last"] == "2024-03-01" and "Elapsed" in run["statistics"]
    assert r.statistics == run["statistics"]
    log = out.log().splitlines()
    assert all(re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[(LOG|DEBUG|ERROR)\] .*", ln) for ln in log)
    assert "2024-01-02 09:00:00 [LOG] start" in log and "2024-01-02 09:00:00 [DEBUG] debug" in log
    assert any("ignoring the start date 2001-01-01" in ln for ln in log)
    assert not any("secret" in ln for ln in log) and any("notify.web" in ln for ln in log)
    chart = json.loads((out.run_dir / "charts" / "chart1.json").read_text())
    assert list(chart) == ["series"] and set(chart["series"]) == {"price", "constant"}
    assert chart["series"]["constant"] == [["2024-01-02", 1.0], ["2024-02-01", 1.0], ["2024-03-01", 1.0]]


def test_run_json_records_data_source(runner):
    """run.json says which data the run read: the version, when it was made, and where its tables come from."""
    r, out = runner(RUN_DIR, date(2024, 1, 1), date(2024, 1, 31))
    assert r.status == "completed", r.error
    data = out.run_json()["data"]
    assert data == runner.store.provenance()
    assert data["version"] == out.run_json()["data_version"] == runner.store.version
    assert data["created_at"] == runner.store.manifest["created_at"]
    assert "FMP" in data["sources"] and data["sources"] == sorted(set(data["sources"]))


def test_run_id_format():
    assert re.fullmatch(r"\d{8}T\d{6}-[0-9a-f]{6}", new_run_id())


def test_dates_from_algorithm_when_not_given(runner):
    code = """
class D(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2024, 2, 1)
        self.set_end_date(2024, 2, 5)
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(9, 0), lambda: self.log("x"))
"""
    r, out = runner(code, None, None)
    assert r.status == "completed", r.error
    assert out.run_json()["start"] == "2024-02-01" and out.run_json()["end"] == "2024-02-05"
    assert out.log().count("[LOG] x") == 3


# -- Failure --


def test_algorithm_error_is_failed_run(runner):
    code = """
class Boom(QCAlgorithm):
    def initialize(self):
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(9, 0), self.go)
    def go(self):
        self.log("got here")
        if self.time.day == 5:
            raise ValueError("on purpose")
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 8))
    assert r.status == "failed" and "on purpose" in r.error and "scheduled event go" in r.error
    assert out.run_json()["status"] == "failed" and "on purpose" in out.run_json()["error"]
    log = out.log()
    assert log.count("got here") == 2 and "[ERROR] scheduled event go raised" in log


# -- Unsupported interfaces --


@pytest.mark.parametrize("line, name, tier", [
    ('self.limit_order("SPY", 10, 400.0)', "limit_order", "tier-2"),      # account and market orders were implemented on 2026-11-26
    ('self.set_fill_model(None)', "set_fill_model", "tier-2"),
    ('self.sma("SPY", 20)', "sma", "tier-2"),
    ('self.add_option("SPY")', "add_option", "tier-3"),
    ('self.add_equity("SPY", Resolution.MINUTE)', "MINUTE", "tier-3"),
    ('self.history(self.symbol("SPY"), 5, Resolution.HOUR)', "HOUR", "tier-3"),
])
def test_unsupported(runner, line, name, tier):
    code = f"""
class U(QCAlgorithm):
    def initialize(self):
        {line}
"""
    with pytest.raises(NotSupported) as e:
        runner(code, date(2024, 3, 1), date(2024, 3, 1))
    assert name in str(e.value) and tier in str(e.value) and "not implemented yet" in str(e.value)
    runs = sorted((runner.tmp / "runs").iterdir())
    assert json.loads((runs[-1] / "run.json").read_text())["status"] == "failed"


def test_plain_attribute_error(runner):
    code = """
class A(QCAlgorithm):
    def initialize(self):
        self.no_such_thing
"""
    r, _ = runner(code, date(2024, 3, 1), date(2024, 3, 1))
    assert r.status == "failed" and "AttributeError" in r.error and "no_such_thing" in r.error


# -- Isolation: two strategies with same-named modules run back to back in one process --


def test_strategy_modules_are_isolated(runner):
    code = """
import model
class I(QCAlgorithm):
    def initialize(self):
        self.object_store.save("value.txt", model.VALUE)
"""
    a = runner.project(code, files={"model.py": 'VALUE = "alpha"\n'}, name="iso_a")
    b = runner.project(code, files={"model.py": 'VALUE = "beta"\n'}, name="iso_b")
    for project, want in ((a, "alpha"), (b, "beta"), (a, "alpha")):
        r, out = runner.run(project, date(2024, 3, 1), date(2024, 3, 1), tag=f"{project.name}-{want}-{runner.n}")
        runner.n += 1
        assert r.status == "completed", r.error
        assert (out.objects / "value.txt").read_text() == want
    import sys
    assert "model" not in sys.modules and "main" not in sys.modules


def test_config_params_and_overrides(runner):
    code = """
class P(QCAlgorithm):
    def initialize(self):
        self.object_store.save("p.json", json.dumps([self.get_parameter("a"), self.get_parameter("b", "default"),
            self.get_parameter("n", 3), self.get_parameter("missing")]))
"""
    project = runner.project(code, params={"a": "config", "n": "7"})
    _r, out = runner.run(project, date(2024, 3, 1), date(2024, 3, 1), params={"a": "cli"})
    assert out.json("p.json") == ["cli", "default", 7, None]
    assert out.run_json()["params"] == {"a": "cli", "n": "7"}


# -- Command line --


def test_cli_backtest_and_live(runner, store, tmp_path, capsys):
    code = """
class C(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2024, 3, 1)
        self.set_end_date(2024, 3, 5)
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(9, 0), self.go)
    def go(self):
        self.emit_insights(Insight.price("SPY", 7, InsightDirection.UP, magnitude=1.0))
"""
    project = runner.project(code)
    base = ["--data", str(store.root), "--objects-dir", str(tmp_path / "pub")]
    assert cli.main(["backtest", str(project), "--run-dir", str(tmp_path / "bt"), *base]) == 0
    assert sorted(p.name for p in (tmp_path / "bt" / "insights").iterdir()) == [
        "2024-03-01.json", "2024-03-04.json", "2024-03-05.json"]
    assert cli.main(["admin", "results", "try", str(project), "--date", "2024-03-06", "--run-dir", str(tmp_path / "lv"), *base]) == 0
    assert (tmp_path / "lv" / "insights" / "2024-03-06.json").exists()
    assert cli.main(["admin", "results", "try", str(project), "--date", "2024-03-09", *base]) == 1          # Saturday
    out = capsys.readouterr().out
    assert "completed" in out and "not a trading day" in out
    assert "Dashboard" not in out                                                       # not registered (--run-dir, no database), and live never is


# -- Settings interfaces --


def test_settings_api(runner):
    code = """
class Settings(QCAlgorithm):
    def initialize(self):
        self.set_cash(1_000_000)
        self.set_benchmark("SPY")
        self.set_time_zone(TimeZones.NEW_YORK)
        spy = self.add_equity("SPY").symbol
        hours = self.securities[spy].exchange.hours
        self.object_store.save("s.json", json.dumps([
            self.benchmark.value, self.live_mode, str(self.start_date), str(self.end_date), str(self.time),
            hours.is_date_open(datetime(2024, 3, 29)), hours.is_date_open(datetime(2024, 3, 28)),
            str(hours.get_next_market_open(datetime(2024, 3, 28, 17, 0), False)),
            str(self.utc_time)]))
"""
    r, out = runner(code, date(2024, 3, 28), date(2024, 3, 28))
    assert r.status == "completed", r.error
    assert out.json("s.json") == ["SPY", False, "2024-03-28 00:00:00", "2024-03-28 00:00:00", "2024-03-28 00:00:00",
                                  False, True, "2024-04-01 09:30:00", "2024-03-28 04:00:00"]


def test_set_time_zone_other_is_unsupported(runner):
    code = """
class TZ(QCAlgorithm):
    def initialize(self):
        self.set_time_zone("Asia/Tokyo")
"""
    with pytest.raises(NotSupported, match="Asia/Tokyo"):
        runner(code, date(2024, 3, 1), date(2024, 3, 1))
