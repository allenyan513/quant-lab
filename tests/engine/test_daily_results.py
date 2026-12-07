"""Daily results (quantlab/live/outputs.py): a live strategy runs for a day -> results/<strategy ID>/<date>.json, never changed once written; uploaded to the canonical copy (bucket)."""
import json
from dataclasses import replace
from datetime import UTC, date, datetime

import pytest

from quantlab.core.settings import Settings
from quantlab.data import mirror
from quantlab.live import outputs

DAY = date(2025, 1, 2)
NOW = datetime(2025, 1, 2, 12, 0, tzinfo=UTC)


def test_output_strategies_are_the_two_in_the_repo():
    got = {s.id: s for s in outputs.output_strategies()}
    assert set(got) == {"long_12m", "short_7d"}
    assert got["long_12m"].version == "v5" and got["short_7d"].version == "short_v1"
    assert got["long_12m"].horizon == "12 个月"


def _t1(strategy_id: str) -> outputs.OutputStrategy:
    s = next(s for s in outputs.output_strategies() if s.id == strategy_id)
    return replace(s, params={**s.params, "version": "t1"})


@pytest.fixture
def long_t1(tmp_path):
    """A copy of long_12m, with the version in the config replaced by the fake model t1."""
    src = _t1("long_12m")
    d = tmp_path / "strategies" / "long_12m"
    d.mkdir(parents=True)
    (d / "main.py").write_text((src.dir / "main.py").read_text())
    (d / "config.json").write_text(json.dumps({"parameters": src.params, "outputs": {"enabled": True, "horizon": "12m"}}))
    return outputs.output_strategies(tmp_path / "strategies")[0]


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
    assert outputs.produce(settings, fresh_store, long_t1, DAY)[0] == "skipped"       # written, so never changed
    assert (fresh_store.root / outputs.path("long_12m", DAY)).read_text() == before

    outputs.produce(settings, fresh_store, long_t1, date(2024, 12, 31), now=NOW)      # back-fill an earlier day: latest does not move
    index = json.loads((fresh_store.root / "results" / "long_12m" / "index.json").read_text())
    assert index["days"] == ["2024-12-31", "2025-01-02"] and index["latest"] == "2025-01-02"


def test_produce_uploads_to_the_origin_and_never_rewrites(fresh_store, fake_models, long_t1, tmp_path):
    origin = tmp_path / "origin"
    origin.mkdir()
    settings = Settings(data_root=fresh_store.root, code_version="test", data_origin=str(origin))
    assert outputs.produce(settings, fresh_store, long_t1, DAY, now=NOW)[0] == "done"
    assert (origin / "results" / "long_12m" / "2025-01-02.json").is_file()
    assert (origin / "results" / "long_12m" / "index.json").is_file()
    # switch machines (the file is not local, but the canonical copy has it): download it first, do not recompute or overwrite
    (fresh_store.root / outputs.path("long_12m", DAY)).unlink()
    (fresh_store.root / mirror.MARK).write_text(str(origin))
    assert outputs.produce(settings, fresh_store, long_t1, DAY)[0] == "skipped"


def test_failed_strategy_raises(fresh_store, fake_models, long_t1):
    settings = Settings(data_root=fresh_store.root)
    with pytest.raises(outputs.OutputError, match="emitted no insights"):
        outputs.produce(settings, fresh_store, long_t1, date(2019, 6, 3))           # the features table does not have this day
    bad = replace(long_t1, params={"version": "nope"})
    (long_t1.dir / "config.json").write_text(json.dumps({"parameters": bad.params, "outputs": {"enabled": True, "horizon": "12m"}}))
    with pytest.raises(outputs.OutputError, match="run failed"):
        outputs.produce(settings, fresh_store, bad, DAY)
    assert not (fresh_store.root / "results" / "long_12m").exists()


# -- History back-filled before a version switch (results/<ID>/history/<version>/) --

def test_history_writes_a_range_once_and_matches_the_daily_result(fresh_store, fake_models, long_t1):
    settings = Settings(data_root=fresh_store.root, code_version="test")
    rep = outputs.produce_history(settings, fresh_store, long_t1, "t1", date(2024, 12, 23), date(2024, 12, 31), now=NOW)
    days = [date(2024, 12, 23), date(2024, 12, 24), date(2024, 12, 26), date(2024, 12, 27), date(2024, 12, 30),
            date(2024, 12, 31)]
    assert rep.written == days and rep.skipped == [] and rep.missing == []
    base = fresh_store.root / "results" / "long_12m" / "history" / "t1"
    index = json.loads((base / "index.json").read_text())
    assert index == {"strategy": "long_12m", "version": "t1", "days": [d.isoformat() for d in days],
                     "first": "2024-12-23", "last": "2024-12-31"}
    hist = json.loads((base / "2024-12-31.json").read_text())
    assert hist["history"] is True and hist["version"] == "t1" and hist["as_of"] == "2024-12-31"
    assert hist["data_through"] == "2024-12-30" and hist["insights"]

    # same version, same day: the insights of the history (a backtest) and of the daily result (single-day live) are the same
    outputs.produce(settings, fresh_store, long_t1, date(2024, 12, 31), now=NOW)
    daily = outputs.read(fresh_store.root, "long_12m", date(2024, 12, 31))
    assert daily["insights"] == hist["insights"] and daily["data_through"] == hist["data_through"]
    assert "history" not in daily

    again = outputs.produce_history(settings, fresh_store, long_t1, "t1", date(2024, 12, 23), date(2025, 1, 2))
    assert again.skipped == days and again.written == [date(2025, 1, 2)]               # already there are skipped: written, so never changed
    assert json.loads((base / "index.json").read_text())["last"] == "2025-01-02"


def test_history_reports_days_the_feature_table_lacks(fresh_store, fake_models, long_t1):
    """The features table's daily grid has only the last 30 trading days: for earlier days the algorithm cannot issue insights; they are recorded in missing, the others are written as usual."""
    settings = Settings(data_root=fresh_store.root)
    rep = outputs.produce_history(settings, fresh_store, long_t1, "t1", date(2024, 10, 1), date(2024, 12, 31))
    assert rep.missing and rep.missing[0] == date(2024, 10, 1) and rep.written
    assert max(rep.missing) < min(rep.written)
    on_disk = {p.stem for p in (fresh_store.root / "results" / "long_12m" / "history" / "t1").glob("2*.json")}
    assert on_disk == {d.isoformat() for d in rep.written}


def test_history_refuses_a_read_only_origin(fresh_store, long_t1):
    settings = Settings(data_root=fresh_store.root, data_origin="https://api.example.invalid")
    with pytest.raises(outputs.OutputError, match="read-only"):
        outputs.produce_history(settings, fresh_store, long_t1, "t1", date(2024, 12, 23), date(2024, 12, 31))


def test_cli_results_history_and_produce(fresh_store, fake_models, tmp_path, monkeypatch, capsys):
    import shutil

    from quantlab.cli import main
    origin = tmp_path / "origin"
    shutil.copytree(fresh_store.root, origin)
    monkeypatch.setenv("QUANTLAB_DATA", str(fresh_store.root))
    monkeypatch.setenv("QUANTLAB_DATA_ORIGIN", str(origin))
    args = ["admin", "results", "history", "long_12m", "--version", "t1", "--from", "2024-12-30", "--to", "2024-12-31"]
    assert main(args) == 0
    assert (origin / "results" / "long_12m" / "history" / "t1" / "2024-12-31.json").is_file()   # uploaded to the canonical copy
    assert main(["admin", "results", "history", "long_12m", "--version", "t1", "--from", "2024-10-01", "--to",
                 "2024-10-02"]) == 1                                                           # not in the features table: failure
    assert main(["admin", "results", "produce", "long_12m", "--date", "2024-12-28"]) == 1                # Saturday
    out = capsys.readouterr().out
    assert "Wrote 2 days" in out and "No insights on 2 days" in out and "not a trading day" in out
    assert main(["admin", "results", "list"]) == 0 and "long_12m  version v5" in capsys.readouterr().out


TOP_KEYS = ["format", "strategy", "version", "as_of", "data_through", "horizon", "generated_at", "code_version",
            "data_version", "params", "insights"]
INSIGHT_KEYS = ["symbol", "sid", "direction", "period_days", "magnitude", "confidence", "weight", "tag", "source_model"]


@pytest.mark.parametrize("strategy_id, period", [("long_12m", 365.0), ("short_7d", None)])
def test_result_file_shape_of_the_output_strategies(fresh_store, strategy_id, period):
    """The result file (format 1) is what readers outside depend on: the real live strategies,
    run on the fake data, write exactly these keys in this order, compactly, and the version from config.json.
    Changing any of this is an interface change (CLAUDE.md rule 3)."""
    from quantlab.testing.trained import fake_trained_models
    s = next(x for x in outputs.output_strategies() if x.id == strategy_id)
    settings = Settings(data_root=fresh_store.root, code_version="test")
    with fake_trained_models(fresh_store.root):                                    # short_v1's trees: a fake file, never the real one
        assert outputs.produce(settings, fresh_store, s, DAY, now=NOW)[0] == "done"
    text = (fresh_store.root / outputs.path(strategy_id, DAY)).read_text(encoding="utf-8")
    body = json.loads(text)
    assert text == json.dumps(body, ensure_ascii=False, separators=(",", ":"))          # compact, non-ASCII kept
    assert list(body) == TOP_KEYS
    assert (body["format"], body["strategy"], body["version"], body["as_of"], body["data_through"]) == (
        1, strategy_id, s.version, "2025-01-02", "2024-12-31")
    assert body["params"] == {"version": s.version} and body["horizon"] == s.horizon
    assert body["generated_at"] == "2025-01-02T12:00:00Z" and body["data_version"] == fresh_store.version
    ups = [i for i in body["insights"] if i["direction"] == "up"]
    assert ups and all(list(i) == INSIGHT_KEYS for i in body["insights"])
    assert {i["direction"] for i in body["insights"]} <= {"up", "flat"}
    assert all(isinstance(i["magnitude"], float) and i["source_model"] == s.version for i in ups)
    assert all(i["magnitude"] is None and i["tag"] for i in body["insights"] if i["direction"] == "flat")
    assert len({i["sid"] for i in body["insights"]}) == len(body["insights"])            # one view per stock
    if period is not None:
        assert {i["period_days"] for i in body["insights"]} == {period}
