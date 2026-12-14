"""ql new (quantlab/engine/templates.py, quantlab/cli/strategy.py): every answer is checked, with the reason and a new prompt
(course rubric P3); the folder is written only from checked answers; a copy never takes the original's models or outputs."""
import json
import shutil

import pytest

from quantlab.cli import main
from quantlab.cli import strategy as cli
from quantlab.engine import registry
from quantlab.engine import templates as tpl

REAL = registry.STRATEGIES / tpl.DEFAULT


@pytest.fixture
def strategies_dir(tmp_path, monkeypatch):
    d = tmp_path / "strategies"
    d.mkdir()
    shutil.copytree(REAL, d / tpl.DEFAULT, ignore=shutil.ignore_patterns("__pycache__"))      # what every new strategy starts from
    monkeypatch.setattr(registry, "STRATEGIES", d)
    monkeypatch.setattr(registry, "git_author", lambda cwd=None: ("member_b", "b@example.com"))
    src = d / "long_x"                                       # a strategy that scores with a frozen model and publishes
    src.mkdir()
    (src / "main.py").write_text("class LongX: pass\n", encoding="utf-8")
    (src / "helpers.py").write_text("X = 1\n", encoding="utf-8")
    (src / "model_vx.py").write_text("VERSION = 'vx'\n", encoding="utf-8")
    (src / "config.json").write_text(json.dumps({"description": "Long X", "parameters": {"version": "vx", "top": "20"},
                                                 "outputs": {"enabled": True, "horizon": "12m"}}), encoding="utf-8")
    return d


def answers(*lines):
    """A fake input(): the answers in order; one too many asked is a test failure."""
    it = iter(lines)

    def read(prompt):
        try:
            return next(it)
        except StopIteration:
            raise AssertionError(f"asked once more than answered: {prompt!r}") from None
    return read


@pytest.mark.parametrize(("raw", "why"), [("RSI Dip", "e.g. rsi_dip"), ("rsi-dip", "e.g. rsi_dip"), ("9lives", "start with a letter"),
                                          ("rsi$", "$ not allowed"), ("", "a name is needed"), ("long_x", "already exists")])
def test_bad_names_say_why(strategies_dir, raw, why):
    with pytest.raises(ValueError, match=why.replace("$", r"\$")):
        tpl.check_name(raw)


def test_names_are_lowered(strategies_dir):
    assert tpl.check_name("  RSI_Dip ") == "rsi_dip"


@pytest.mark.parametrize(("key", "default", "raw", "ok"), [("top", "20", "15", "15"), ("top", "20", "abc", None), ("top", "20", "0", None),
                                                           ("max_weight", "0.1", "0.2", "0.2"), ("max_weight", "0.1", "x", None),
                                                           ("grid", "M", "D", "D"), ("grid", "M", "a b", None), ("top", "20", "", None)])
def test_parameters_keep_their_kind(key, default, raw, ok):
    if ok is None:
        with pytest.raises(ValueError):
            tpl.check_param(key, default, raw)
    else:
        assert tpl.check_param(key, default, raw) == ok


def test_email_and_description():
    assert tpl.check_email("") is None and tpl.check_email(" a@b.co ") == "a@b.co"
    with pytest.raises(ValueError, match="not an email"):
        tpl.check_email("a@b")
    assert tpl.check_description("  two   spaces ") == "two spaces" and tpl.check_description("") == ""   # optional
    with pytest.raises(ValueError, match="one sentence"):
        tpl.check_description("x" * (tpl.MAX_DESCRIPTION + 1))


def test_templates_are_ml_then_every_strategy(strategies_dir):
    found = tpl.templates()
    assert [t.name for t in found] == ["ml", "long_x", tpl.DEFAULT]
    assert found[1].parameters == {"version": "vx", "top": "20"} and found[1].description == "Long X"


def test_questions_ask_again_until_each_answer_is_right(strategies_dir, capsys):
    spec = cli._ask_spec(tpl.template(tpl.DEFAULT), {"bonds": "IEF"}, read=answers(
        "RSI Dip", "rsi_dip",                    # 1 name: a space, then right
        "",                                      # 2 author: git's
        "nope", "",                              #   email: not one, then git's
        "x" * 201, "Buys the dip",               # 3 description: too long, then one sentence (empty is fine too)
        "maybe", ""))                            # create it: not y or n, then yes
    assert spec == tpl.Spec("rsi_dip", tpl.DEFAULT, "member_b", "b@example.com", "Buys the dip", {"bonds": "IEF"})
    err = capsys.readouterr().err
    for why in ("e.g. rsi_dip", "not an email", "keep it to one sentence", "type y or n"):
        assert why in err


def test_refusing_the_summary_writes_nothing(strategies_dir, monkeypatch):
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", answers("idea", "", "", "", "n"))   # no description: fine
    assert main(["new"]) == 1
    assert not (strategies_dir / "idea").exists()


def test_ctrl_c_writes_nothing(strategies_dir, monkeypatch):
    def stop(prompt):
        raise KeyboardInterrupt
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", stop)
    assert main(["new"]) == 130
    assert sorted(p.name for p in strategies_dir.iterdir()) == ["long_x", tpl.DEFAULT]


def test_no_name_off_a_terminal_exits_with_how_to(strategies_dir, monkeypatch, capsys):
    monkeypatch.setattr("sys.stdin.isatty", lambda: False)
    assert main(["new"]) == 2
    assert "uv run ql new rsi_dip" in capsys.readouterr().err


def test_options_go_through_the_same_checks(strategies_dir, capsys):
    assert main(["new", "Bad Name"]) == 2
    assert main(["new", "ok_one", "--template", "nope"]) == 2
    assert "no template 'nope': one of ml, long_x" in capsys.readouterr().err
    assert main(["new", "ok_one", "--template", "long_x", "--param", "top=-1"]) == 2
    assert "whole number above 0" in capsys.readouterr().err
    assert not (strategies_dir / "ok_one").exists()


def test_a_new_strategy_is_the_default_template_without_asking(strategies_dir, monkeypatch, capsys):
    """Allen 2026-12-11: ql new asks name, author and description, never a template; the folder backtests as it is."""
    monkeypatch.setattr("sys.stdin.isatty", lambda: True)
    monkeypatch.setattr("builtins.input", answers("my_idea", "", "", "", ""))
    assert main(["new"]) == 0
    out = capsys.readouterr().out
    d = strategies_dir / "my_idea"
    assert (d / "main.py").read_text(encoding="utf-8") == (REAL / "main.py").read_text(encoding="utf-8")
    assert json.loads((d / "research.ipynb").read_text(encoding="utf-8"))["cells"] == []
    assert "uv run ql backtest my_idea" in out and "ql research" not in out              # nothing to run in an empty notebook
    assert json.loads((d / "config.json").read_text(encoding="utf-8"))["parameters"] == {"bonds": "IEF"}


def test_a_copy_takes_the_code_not_the_models_or_the_outputs(strategies_dir, monkeypatch):
    from quantlab import models
    monkeypatch.setattr(models, "all_versions", lambda product=None: ["vx"])
    assert main(["new", "my_long", "--template", "long_x", "--param", "top=10", "--description", "Mine"]) == 0
    d = strategies_dir / "my_long"
    assert sorted(p.name for p in d.iterdir()) == ["README.md", "config.json", "helpers.py", "main.py", "research.ipynb"]
    nb = json.loads((d / "research.ipynb").read_text(encoding="utf-8"))           # long_x has none: it gets the study notebook
    code = "".join("".join(c["source"]) + "\n" for c in nb["cells"] if c["cell_type"] == "code")
    compile(code, "research.ipynb", "exec")
    assert "models.get(params[\"version\"]).FEATURES" in code and "object_store.save" not in code     # studies, saves nothing
    assert "a copy of `long_x`" in "".join(nb["cells"][0]["source"])
    assert (d / "main.py").read_text(encoding="utf-8") == "class LongX: pass\n"
    assert json.loads((d / "config.json").read_text(encoding="utf-8")) == {
        "author": "member_b", "author_email": "b@example.com", "description": "Mine", "parameters": {"version": "vx", "top": "10"},
        "outputs": {"enabled": False}, "live_trade": {"enabled": False}}
    assert "Copied from `strategies/long_x/`" in (d / "README.md").read_text(encoding="utf-8")


def test_a_copy_keeps_the_original_notebook(strategies_dir):
    (strategies_dir / "long_x" / "research.ipynb").write_text('{"cells": []}', encoding="utf-8")
    assert main(["new", "my_long", "--template", "long_x"]) == 0
    assert (strategies_dir / "my_long" / "research.ipynb").read_text(encoding="utf-8") == '{"cells": []}'
