"""输出和运行：object_store、运行目录、不支持的接口、隔离、失败、命令行。"""
import json
import re
from datetime import date

import pytest

from quantlab import cli
from quantlab.contracts.errors import NotSupported
from quantlab.engine.objectstore import ObjectStore
from quantlab.engine.results import new_run_id

# —— object_store ——


def test_objectstore_unit(tmp_path):
    pub, run = tmp_path / "pub", tmp_path / "run"
    (pub / "a").mkdir(parents=True)
    (pub / "a" / "k.txt").write_text("公共")
    (pub / "only.txt").write_text("只在公共目录")
    o = ObjectStore(run, [pub])
    assert o.read("a/k.txt") == "公共" and o.contains_key("only.txt")
    assert o.save("a/k.txt", "运行目录") and o.read("a/k.txt") == "运行目录"
    assert (pub / "a" / "k.txt").read_text() == "公共"                   # 公共目录没被改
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
        self.object_store.save("stock_grades/%s/%s.json" % ("daily" if self.live_mode else "backtest",
                               self.time.date()), "{}")
        self.object_store.save("seen.txt", self.object_store.read("shared/in.txt"))
"""


def test_objectstore_backtest_vs_live(runner, tmp_path):
    pub = tmp_path / "pub"
    (pub / "shared").mkdir(parents=True)
    (pub / "shared" / "in.txt").write_text("公共的输入")
    project = runner.project(STORE_ALGO)
    r, out = runner.run(project, date(2024, 3, 1), date(2024, 3, 1), objects_dir=pub)
    assert r.status == "completed", r.error
    assert (out.run_dir / "objects" / "shared" / "out.txt").read_text() == "backtest"
    assert (out.run_dir / "objects" / "seen.txt").read_text() == "公共的输入"     # 读：运行目录优先，再找公共目录
    assert not (pub / "shared" / "out.txt").exists()                              # 回测不弄脏公共目录
    assert (out.run_dir / "grades" / "2024-03-01.json").exists()                  # 评级收进 grades/
    r, out = runner.run(project, date(2024, 3, 4), date(2024, 3, 4), objects_dir=pub, live_mode=True)
    assert r.status == "completed", r.error
    assert (pub / "shared" / "out.txt").read_text() == "live"                     # live_mode 直接写公共目录
    assert (pub / "stock_grades" / "daily" / "2024-03-04.json").exists()
    assert r.statistics["评级日"] == "1"
    assert not (out.run_dir / "grades").exists()


# —— 运行目录 ——

RUN_DIR = """
class RunDir(QCAlgorithm):
    def initialize(self):
        self.set_start_date(2001, 1, 1)
        self.spy = self.add_equity("SPY").symbol
        self.schedule.on(self.date_rules.month_start(), self.time_rules.at(9, 0), self.go)
    def go(self):
        self.log("开始")
        self.debug("调试")
        self.plot("图一", "价格", self.securities[self.spy].price)
        self.plot("图一", "常数", 1)
        self.set_runtime_statistic("最后", str(self.time.date()))
        self.notify.web("https://example.invalid/hook", "正文", {"Authorization": "Bearer 机密"})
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
    assert run["statistics"]["最后"] == "2024-03-01" and "用时" in run["statistics"] and "评级日" in run["statistics"]
    assert r.statistics == run["statistics"]
    log = out.log().splitlines()
    assert all(re.fullmatch(r"\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2} \[(LOG|DEBUG|ERROR)\] .*", ln) for ln in log)
    assert "2024-01-02 09:00:00 [LOG] 开始" in log and "2024-01-02 09:00:00 [DEBUG] 调试" in log
    assert any("开始日期 2001-01-01 不用" in ln for ln in log)
    assert not any("机密" in ln for ln in log) and any("notify.web" in ln for ln in log)
    chart = json.loads((out.run_dir / "charts" / "图一.json").read_text())
    assert list(chart) == ["series"] and set(chart["series"]) == {"价格", "常数"}
    assert chart["series"]["常数"] == [["2024-01-02", 1.0], ["2024-02-01", 1.0], ["2024-03-01", 1.0]]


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


# —— 失败 ——


def test_algorithm_error_is_failed_run(runner):
    code = """
class Boom(QCAlgorithm):
    def initialize(self):
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(9, 0), self.go)
    def go(self):
        self.log("到这里")
        if self.time.day == 5:
            raise ValueError("故意的")
"""
    r, out = runner(code, date(2024, 3, 4), date(2024, 3, 8))
    assert r.status == "failed" and "故意的" in r.error and "定时事件 go" in r.error
    assert out.run_json()["status"] == "failed" and "故意的" in out.run_json()["error"]
    log = out.log()
    assert log.count("到这里") == 2 and "[ERROR] 定时事件 go 抛出异常" in log


# —— 不支持的接口 ——


@pytest.mark.parametrize("line, name, tier", [
    ('self.limit_order("SPY", 10, 400.0)', "limit_order", "第二层"),      # 账户和市价单 2026-11-26 实现了
    ('self.set_fill_model(None)', "set_fill_model", "第二层"),
    ('self.sma("SPY", 20)', "sma", "第二层"),
    ('self.add_option("SPY")', "add_option", "第三层"),
    ('self.add_equity("SPY", Resolution.MINUTE)', "MINUTE", "第三层"),
    ('self.history(self.symbol("SPY"), 5, Resolution.HOUR)', "HOUR", "第三层"),
])
def test_unsupported(runner, line, name, tier):
    code = f"""
class U(QCAlgorithm):
    def initialize(self):
        {line}
"""
    with pytest.raises(NotSupported) as e:
        runner(code, date(2024, 3, 1), date(2024, 3, 1))
    assert name in str(e.value) and tier in str(e.value) and "还没有实现" in str(e.value)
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


# —— 隔离：同一进程连跑两个有同名模块的策略 ——


def test_strategy_modules_are_isolated(runner):
    code = """
import model
class I(QCAlgorithm):
    def initialize(self):
        self.object_store.save("value.txt", model.VALUE)
"""
    a = runner.project(code, files={"model.py": 'VALUE = "甲"\n'}, name="iso_a")
    b = runner.project(code, files={"model.py": 'VALUE = "乙"\n'}, name="iso_b")
    for project, want in ((a, "甲"), (b, "乙"), (a, "甲")):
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
        self.object_store.save("p.json", json.dumps([self.get_parameter("a"), self.get_parameter("b", "默认"),
            self.get_parameter("n", 3), self.get_parameter("missing")]))
"""
    project = runner.project(code, params={"a": "配置", "n": "7"})
    r, out = runner.run(project, date(2024, 3, 1), date(2024, 3, 1), params={"a": "命令行"})
    assert out.json("p.json") == ["命令行", "默认", 7, None]
    assert out.run_json()["params"] == {"a": "命令行", "n": "7"}


# —— 命令行 ——


def test_cli_backtest_and_live(runner, store, tmp_path, capsys):
    code = """
class C(QCAlgorithm):
    def initialize(self):
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(9, 0), self.go)
    def go(self):
        self.object_store.save(f"stock_grades/{'daily' if self.live_mode else 'backtest'}/{self.time.date()}.json", "{}")
"""
    project = runner.project(code)
    base = ["--data", str(store.root), "--objects-dir", str(tmp_path / "pub")]
    assert cli.main(["backtest", str(project), "--start", "2024-03-01", "--end", "2024-03-05",
                     "--run-dir", str(tmp_path / "bt"), *base]) == 0
    assert sorted(p.name for p in (tmp_path / "bt" / "grades").iterdir()) == [
        "2024-03-01.json", "2024-03-04.json", "2024-03-05.json"]
    assert cli.main(["live", str(project), "--date", "2024-03-06", "--run-dir", str(tmp_path / "lv"), *base]) == 0
    assert (tmp_path / "pub" / "stock_grades" / "daily" / "2024-03-06.json").exists()
    assert cli.main(["live", str(project), "--date", "2024-03-09", *base]) == 1          # 星期六
    out = capsys.readouterr().out
    assert "completed" in out and "不是交易日" in out


# —— 设置类的接口 ——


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
