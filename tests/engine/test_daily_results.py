"""每天的结果（quantlab/outputs.py）：上线的策略跑一天 → results/<策略ID>/<日期>.json，写了不改；传到正本。"""
import json
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from quantlab import outputs
from quantlab.core.settings import Settings
from quantlab.data import mirror

DAY = date(2025, 1, 2)
NOW = datetime(2025, 1, 2, 12, 0, tzinfo=UTC)


def test_live_strategies_are_the_two_in_the_repo():
    got = {s.id: s for s in outputs.live_strategies()}
    assert set(got) == {"long_12m", "short_7d"}
    assert got["long_12m"].version == "v5" and got["short_7d"].version == "short_v1"
    assert got["long_12m"].horizon == "12 个月"


def _t1(strategy_id: str) -> outputs.LiveStrategy:
    s = next(s for s in outputs.live_strategies() if s.id == strategy_id)
    return replace(s, params={**s.params, "version": "t1"})


@pytest.fixture
def long_t1(tmp_path):
    """long_12m 的副本，config 里的版本换成假模型 t1。"""
    src = _t1("long_12m")
    d = tmp_path / "strategies" / "long_12m"
    d.mkdir(parents=True)
    (d / "main.py").write_text((src.dir / "main.py").read_text())
    (d / "config.json").write_text(json.dumps({"live": True, "horizon": src.horizon, "parameters": src.params}))
    return outputs.live_strategies(tmp_path / "strategies")[0]


def test_produce_writes_once_and_keeps_an_index(fresh_store, fake_models, long_t1):
    settings = Settings(data_root=fresh_store.root, code_version="test")
    state, detail = outputs.produce(settings, fresh_store, long_t1, DAY, now=NOW)
    assert state == "done" and "results/long_12m/2025-01-02.json" in detail
    body = outputs.read(fresh_store.root, "long_12m", DAY)
    assert {k: body[k] for k in ("format", "strategy", "version", "as_of", "data_through", "horizon", "generated_at",
                                 "code_version", "data_version")} == {
        "format": 1, "strategy": "long_12m", "version": "t1", "as_of": "2025-01-02", "data_through": "2024-12-31",
        "horizon": "12 个月", "generated_at": "2025-01-02T12:00:00Z", "code_version": "test",
        "data_version": fresh_store.version}
    up = [i for i in body["insights"] if i["direction"] == "up"]
    assert up and all(set(i) == {"symbol", "sid", "direction", "period_days", "magnitude", "confidence", "weight",
                                 "tag", "source_model"} for i in body["insights"])
    index = json.loads((fresh_store.root / "results" / "long_12m" / "index.json").read_text())
    assert index == {"strategy": "long_12m", "days": ["2025-01-02"], "latest": "2025-01-02", "version": "t1"}

    before = (fresh_store.root / outputs.path("long_12m", DAY)).read_text()
    assert outputs.produce(settings, fresh_store, long_t1, DAY)[0] == "skipped"       # 写了不改
    assert (fresh_store.root / outputs.path("long_12m", DAY)).read_text() == before

    outputs.produce(settings, fresh_store, long_t1, date(2024, 12, 31), now=NOW)      # 补一天以前的：latest 不动
    index = json.loads((fresh_store.root / "results" / "long_12m" / "index.json").read_text())
    assert index["days"] == ["2024-12-31", "2025-01-02"] and index["latest"] == "2025-01-02"


def test_produce_uploads_to_the_origin_and_never_rewrites(fresh_store, fake_models, long_t1, tmp_path):
    origin = tmp_path / "origin"
    origin.mkdir()
    settings = Settings(data_root=fresh_store.root, code_version="test", data_origin=str(origin))
    assert outputs.produce(settings, fresh_store, long_t1, DAY, now=NOW)[0] == "done"
    assert (origin / "results" / "long_12m" / "2025-01-02.json").is_file()
    assert (origin / "results" / "long_12m" / "index.json").is_file()
    # 换一台机器（本地没有这个文件，正本里有）：先下载下来，不重算、不覆盖
    (fresh_store.root / outputs.path("long_12m", DAY)).unlink()
    (fresh_store.root / mirror.MARK).write_text(str(origin))
    assert outputs.produce(settings, fresh_store, long_t1, DAY)[0] == "skipped"


def test_failed_strategy_raises(fresh_store, fake_models, long_t1):
    settings = Settings(data_root=fresh_store.root)
    with pytest.raises(outputs.OutputError, match="没有发出看法"):
        outputs.produce(settings, fresh_store, long_t1, date(2019, 6, 3))           # 因子表里没有这一天
    bad = replace(long_t1, params={"version": "nope"})
    (long_t1.dir / "config.json").write_text(json.dumps({"live": True, "parameters": bad.params}))
    with pytest.raises(outputs.OutputError, match="运行失败"):
        outputs.produce(settings, fresh_store, bad, DAY)
    assert not (fresh_store.root / "results" / "long_12m").exists()
