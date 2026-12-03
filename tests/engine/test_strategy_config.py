"""config.json of a strategy (quantlab/engine/strategy_config.py): every one in git is readable, and the reader refuses what it doesn't know."""
import json
import subprocess

import pytest

from quantlab.core.settings import REPO
from quantlab.engine import strategy_config as sc


def _tracked() -> list[str]:
    """The strategy config files in git (a teammate's untracked folder is theirs to fix, and CI only sees git)."""
    out = subprocess.run(["git", "ls-files", "strategies/*/config.json"], cwd=REPO, capture_output=True, text=True, check=True)
    return [line for line in out.stdout.splitlines() if line]


def test_every_config_in_git_is_readable():
    files = _tracked()
    assert len(files) >= 4
    for f in files:
        sc.load((REPO / f).parent)                                            # raises with the file and the reason


def test_the_two_strategies_with_outputs_are_unchanged_for_readers():
    """The migration from "live": true kept which strategies publish, their versions and the horizon text in the result files."""
    got = {c.name: c for c in (sc.load((REPO / f).parent) for f in _tracked()) if c.outputs.enabled}
    assert set(got) == {"long_12m", "short_7d"}
    assert got["long_12m"].outputs.horizon_text() == "12 个月" and got["short_7d"].outputs.horizon_text() == "7 个交易日"
    assert got["long_12m"].parameters["version"] == "v5" and got["short_7d"].parameters["version"] == "short_v1"


def test_defaults_when_sections_are_missing():
    c = sc.parse("bare", {})
    assert c == sc.StrategyConfig("bare")
    assert not c.outputs.enabled and not c.paper_trade.enabled and not c.live_trade.enabled


def test_a_full_config():
    c = sc.parse("long_12m", {"author": "me", "description": " d ", "parameters": {"version": "v5", "top": 20},
                              "outputs": {"enabled": True, "schedule": "daily", "format": 1, "horizon": "12m"},
                              "paper_trade": {"enabled": False}, "live_trade": {"enabled": False}})
    assert c.description == "d" and c.parameters == {"version": "v5", "top": "20"}
    assert c.outputs == sc.Outputs(True, "daily", 1, "12m")


def test_paper_trade_can_be_on():
    assert sc.parse("algo", {"paper_trade": {"enabled": True}}).paper_trade.enabled


@pytest.mark.parametrize("raw, why", [
    ({"title": "Long 12m"}, '"title" was dropped on 2026-12-01: the folder name is the name'),
    ({"live": True}, '"live" was dropped'),
    ({"horizon": "12 个月"}, '"horizon" was dropped'),
    ({"outputz": {}}, "unknown key(s) outputz"),
    ({"outputs": {"enabled": "yes"}}, '"outputs.enabled" must be true or false'),
    ({"outputs": {"path": "x"}}, '"outputs" has unknown key(s) path'),
    ({"outputs": {"schedule": "hourly"}}, '"outputs.schedule" must be one of daily'),
    ({"outputs": {"format": 2}}, '"outputs.format" must be one of 1'),
    ({"outputs": {"horizon": "12 months"}}, '"outputs.horizon" must look like'),
    ({"outputs": {"enabled": True, "horizon": "12m"}}, 'needs "parameters.version"'),
    ({"parameters": {"version": "v5"}, "outputs": {"enabled": True}}, 'needs "outputs.horizon"'),
    ({"live_trade": {"enabled": True}}, '"live_trade" is not built yet'),
    ({"parameters": {"top": [1]}}, '"parameters" must be an object of strings or numbers'),
    ([], "must be a JSON object"),
])
def test_refused(raw, why):
    with pytest.raises(sc.ConfigError) as e:
        sc.parse("algo", raw)
    assert str(e.value).startswith("strategies/algo/config.json: ") and why in str(e.value)


def test_load_all_keeps_the_good_and_names_the_bad(tmp_path):
    for name, cfg in (("good", {"description": "ok"}), ("old", {"title": "Old"}), ("no_config", None)):
        (tmp_path / name).mkdir()
        (tmp_path / name / "main.py").write_text("x = 1\n")
        if cfg is not None:
            (tmp_path / name / "config.json").write_text(json.dumps(cfg))
    (tmp_path / "not_a_strategy").mkdir()                                    # no main.py
    (tmp_path / "broken").mkdir()
    (tmp_path / "broken" / "main.py").write_text("x = 1\n")
    (tmp_path / "broken" / "config.json").write_text("{nope")
    good, bad = sc.load_all(tmp_path)
    assert [c.name for c in good] == ["good", "no_config"]
    assert set(bad) == {"old", "broken"} and "not valid JSON" in bad["broken"]


def test_output_strategies_leave_out_a_refused_config(tmp_path, caplog):
    """One teammate's broken config.json must not stop the others' results: it is left out, with a warning."""
    from quantlab.live import outputs
    for name, cfg in (("long_12m", {"parameters": {"version": "v5"}, "outputs": {"enabled": True, "horizon": "12m"}}),
                      ("typo", {"parameters": {"version": "v1"}, "output": {"enabled": True}})):
        (tmp_path / name).mkdir()
        (tmp_path / name / "main.py").write_text("x = 1\n")
        (tmp_path / name / "config.json").write_text(json.dumps(cfg))
    got = outputs.output_strategies(tmp_path)
    assert [(s.id, s.horizon, s.version) for s in got] == [("long_12m", "12 个月", "v5")]
    assert "strategies/typo/config.json: unknown key(s) output" in caplog.text


def test_ql_paper_enable_sets_only_that_field(tmp_path, monkeypatch, capsys):
    """ql admin paper enable (2026-12-03) turns paper_trade on in config.json, keeps every other key in its order, and says what is next."""
    from quantlab.cli import main
    from quantlab.engine import registry
    monkeypatch.setattr(registry, "STRATEGIES", tmp_path)
    d = tmp_path / "idea"
    d.mkdir()
    (d / "main.py").write_text("x = 1\n")
    raw = {"author": "member_a", "description": "one sentence", "parameters": {"top": "20"}, "live_trade": {"enabled": False}}
    (d / "config.json").write_text(json.dumps(raw, indent=2) + "\n")
    assert main(["admin", "paper", "enable", "idea"]) == 0
    out = capsys.readouterr().out
    assert out.startswith("✓ Paper trading turned on for idea\n") and "uv run ql admin paper list" in out
    got = json.loads((d / "config.json").read_text())
    assert list(got) == [*raw, "paper_trade"] and got["paper_trade"] == {"enabled": True} and sc.load(d).paper_trade.enabled
    assert main(["admin", "paper", "enable", "idea"]) == 0 and "was already on" in capsys.readouterr().out
    assert main(["admin", "paper", "enable", "no_such"]) == 1
    (tmp_path / "bare").mkdir()
    (tmp_path / "bare" / "main.py").write_text("x = 1\n")                     # no config.json yet: one is written
    assert sc.set_paper_trade(tmp_path / "bare") is True and sc.load(tmp_path / "bare").paper_trade.enabled
