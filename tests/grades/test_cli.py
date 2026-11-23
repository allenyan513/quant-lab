"""命令行：ql admin、ql grades、ql web 的判断。用假数据目录和临时 Postgres。"""
import json

import pytest

from quantlab.api import cli as web_cli
from quantlab.cli import main


@pytest.fixture
def env(monkeypatch, store, pg):
    monkeypatch.setenv("QUANTLAB_DATA", str(store.root))
    monkeypatch.setenv("QCLAB_DATABASE_URL", pg)
    monkeypatch.delenv("QCLAB_API_TOKEN", raising=False)
    monkeypatch.setenv("QUANTLAB_CODE_VERSION", "test123")     # 不用工作区的 git 版本：改着代码跑测试时它带 -dirty
    return pg


def _json(out):
    return json.loads("\n".join(ln for ln in out.splitlines() if not ln.startswith('{"severity"')))


def test_dry_run_prints_counts(env, capsys):
    assert main(["grades", "run", "--date", "2025-01-02", "--models", "v4,v5", "--dry-run"]) == 0
    out = _json(capsys.readouterr().out)
    assert [o["model_version"] for o in out] == ["v4", "v5"]
    assert out[0]["data_through"] == "2024-12-31" and out[0]["counts"]["S"] > 0
    assert any("股票池大小" in p for p in out[0]["problems"])               # 假数据的股票池太小，正式发布会被拦


def test_missing_day_says_build_features_first(env):
    with pytest.raises(SystemExit, match="ql features build"):
        main(["grades", "run", "--date", "2025-01-03", "--dry-run"])


def test_admin_then_run_then_status_and_compare(env, capsys, monkeypatch):
    from quantlab.products.grades import daily
    monkeypatch.setattr(daily, "MIN_UNIVERSE", 1)
    assert main(["admin", "add-model", "v4"]) == 0                         # 其余从模型文件里取
    assert main(["admin", "add-model", "v5", "--file", "long_v5"]) == 0
    assert main(["admin", "set-primary", "v5", "--from", "2024-12-01", "--by", "allen"]) == 0
    assert main(["admin", "add-shadow", "v4", "--from", "2024-12-01", "--by", "allen"]) == 0
    capsys.readouterr()
    assert main(["admin", "list", "--product", "grades"]) == 0
    listed = _json(capsys.readouterr().out)
    assert [(m["model_version"], m["model_file"], m["assignments"][0]["role"]) for m in listed] == [
        ("v4", "long_v4", "shadow"), ("v5", "long_v5", "primary")]
    assert main(["admin", "add-shadow", "v4", "--from", "2024-12-05"]) == 2        # AdminError：退出码 2

    assert main(["grades", "run", "--date", "2025-01-02"]) == 0
    steps = _json(capsys.readouterr().out)
    assert [(s["model_version"], s["state"]) for s in steps] == [("v5", "published"), ("v4", "published")]
    assert main(["grades", "run", "--date", "2025-01-02", "--test", "--models", "v4"]) == 0
    assert _json(capsys.readouterr().out)[0]["model_version"] == "v4-test"

    assert main(["grades", "status", "--date", "2025-01-02"]) == 0
    status = _json(capsys.readouterr().out)
    assert [(m["model_version"], m["last_status"]) for m in status["models"]] == [("v5", "succeeded"), ("v4", "succeeded")]

    assert main(["grades", "compare", "v4@2025-01-02", "v4-test@2025-01-02"]) == 0
    text = capsys.readouterr().out
    assert "同档 100.0%" in text and "名次相关 1.000" in text


def test_add_model_without_a_model_file_needs_the_fields(env, capsys):
    assert main(["admin", "add-model", "v99"]) == 2
    assert "--schema" in capsys.readouterr().err


@pytest.mark.parametrize("url, local", [
    ("postgresql://postgres@/postgres?host=/tmp/ql-pg-x/s", True),
    ("postgresql://u@localhost:5432/qclab", True),
    ("postgresql://u:p@127.0.0.1/qclab", True),
    ("postgresql://u:p@ep-cool-name-123.us-east-2.aws.neon.tech/qclab?sslmode=require", False),
])
def test_web_knows_a_local_database(url, local):
    assert web_cli.is_local(url) is local
