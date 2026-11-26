"""CLI: ql versions, ql grades, ql web checks. Uses a fake data directory and a temporary Postgres."""
import json

import pytest

from quantlab.api import cli as web_cli
from quantlab.cli import main


@pytest.fixture
def env(monkeypatch, store, pg):
    monkeypatch.setenv("QUANTLAB_DATA", str(store.root))
    monkeypatch.setenv("QCLAB_DATABASE_URL", pg)
    monkeypatch.delenv("QCLAB_API_TOKEN", raising=False)
    monkeypatch.setenv("QUANTLAB_CODE_VERSION", "test123")     # not the working tree's git version: it has -dirty while code is being edited
    return pg


def _json(out):
    return json.loads("\n".join(ln for ln in out.splitlines() if not ln.startswith('{"severity"')))


def test_dry_run_prints_counts(env, capsys):
    assert main(["grades", "run", "--date", "2025-01-02", "--models", "v4,v5", "--dry-run"]) == 0
    out = _json(capsys.readouterr().out)
    assert [o["model_version"] for o in out] == ["v4", "v5"]
    assert out[0]["data_through"] == "2024-12-31" and out[0]["counts"]["S"] > 0
    assert any("股票池大小" in p for p in out[0]["problems"])               # the fake universe is too small; a real publish would be stopped


def test_missing_day_says_build_features_first(env):
    with pytest.raises(SystemExit, match="ql features build"):
        main(["grades", "run", "--date", "2025-01-03", "--dry-run"])


def test_release_then_run_then_status_and_compare(env, capsys, monkeypatch):
    from quantlab.sweetvaluelab import daily
    monkeypatch.setattr(daily, "MIN_UNIVERSE", 1)
    assert main(["versions", "release", "v5", "--from", "2024-12-01", "--no-history", "--by", "allen"]) == 0  # registered automatically
    assert main(["versions", "release", "v5", "--from", "2024-12-05", "--no-history"]) == 2      # already the current version: exit code 2
    capsys.readouterr()

    assert main(["grades", "run", "--date", "2025-01-02"]) == 0
    steps = _json(capsys.readouterr().out)
    assert [(s["model_version"], s["role"], s["state"]) for s in steps] == [("v5", "primary", "published")]
    assert main(["grades", "status", "--date", "2025-01-02"]) == 0
    status = _json(capsys.readouterr().out)
    assert [(m["model_version"], m["last_status"]) for m in status["models"]] == [("v5", "succeeded")]

    # switch to v4: first backfill 2025-01-02 (v4 published as shadow that day), then current from 01-03
    assert main(["versions", "release", "v4", "--from", "2025-01-03", "--history-from", "2025-01-02"]) == 0
    capsys.readouterr()
    assert main(["versions", "list", "--product", "grades"]) == 0
    listed = _json(capsys.readouterr().out)
    assert [(m["model_version"], m["model_file"], [(str(a["effective_from"]), a["effective_to"] and str(a["effective_to"]))
                                                   for a in m["assignments"]]) for m in listed] == [
        ("v4", "long_v4", [("2025-01-03", None)]), ("v5", "long_v5", [("2024-12-01", "2025-01-02")])]
    assert main(["grades", "status", "--date", "2025-01-02"]) == 0
    assert [m["model_version"] for m in _json(capsys.readouterr().out)["models"]] == ["v5"]

    assert main(["grades", "run", "--date", "2025-01-02", "--test", "--models", "v4"]) == 0
    assert _json(capsys.readouterr().out)[0]["model_version"] == "v4-test"

    assert main(["grades", "compare", "v4@2025-01-02", "v4-test@2025-01-02"]) == 0
    text = capsys.readouterr().out
    assert "same grade 100.0%" in text and "rank correlation 1.000" in text


def test_release_without_a_model_file_needs_the_fields(env, capsys):
    assert main(["versions", "release", "v99", "--from", "2025-01-02", "--no-history"]) == 2
    assert "--schema" in capsys.readouterr().err


@pytest.mark.parametrize("url, local", [
    ("postgresql://postgres@/postgres?host=/tmp/ql-pg-x/s", True),
    ("postgresql://u@localhost:5432/qclab", True),
    ("postgresql://u:p@127.0.0.1/qclab", True),
    ("postgresql://u:p@ep-cool-name-123.us-east-2.aws.neon.tech/qclab?sslmode=require", False),
])
def test_web_knows_a_local_database(url, local):
    assert web_cli.is_local(url) is local
