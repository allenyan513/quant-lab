"""Configuration, table schemas, the command-line dispatcher."""
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from quantlab import cli
from quantlab.core import settings
from quantlab.core.errors import ConfigError, DataCheckFailed, NotSupported, SchemaError
from quantlab.data.schemas import FEATURE_BASE, STATEMENT_ITEMS, TABLES

D = date(2026, 11, 20)


# -- configuration --

def test_settings_defaults_and_overrides():
    s = settings.load({})
    assert s.data_root == settings.REPO / "data" and s.api_token is None
    assert (s.fmp_rate, s.fmp_budget_gb) == (settings.FMP_RATE, 10.0) == (600, 10.0)
    assert s.data_origin is None and s.code_version
    s = settings.load({"QUANTLAB_DATA": "/data", "QUANTLAB_API_TOKEN": "t", "QUANTLAB_FMP_API_KEY": "k", "QUANTLAB_FMP_RATE": "300",
                       "QUANTLAB_CODE_VERSION": "abc1234"})
    assert s == settings.Settings(data_root=Path("/data"), api_token="t", fmp_api_key="k",
                                  code_version="abc1234")                         # the rate is a constant: QUANTLAB_FMP_RATE is not read


# -- table schemas --

def test_every_table_has_a_sane_spec():
    for name, spec in TABLES.items():
        assert spec.name == name and set(spec.key) <= set(spec.columns)
        # calendar is the clock; wrong_values is not dated data but a list every read leaves out
        # (values a reviewer judged wrong, quality.wrong_values)
        assert name in ("calendar", "wrong_values") or "known_date" in spec.columns
        assert spec.date_col is None or spec.date_col in spec.columns
        assert not spec.by_year or spec.date_col
        assert list(spec.empty().columns) == list(spec.columns)
    assert set(STATEMENT_ITEMS) <= set(TABLES["statements"].columns)
    assert FEATURE_BASE == list(TABLES["features"].columns)
    assert not TABLES["delistings"].visible and TABLES["features"].open_columns


def test_arrow_accepts_the_usual_python_types():
    df = pd.DataFrame({"sid": [1.0, 2.0], "date": [date(2024, 1, 2), "2024-01-03"], "ratio": [4, 0.1],
                       "known_date": pd.to_datetime(["2024-01-02", "2024-01-03"])})
    t = TABLES["splits"].arrow(df)
    assert [str(f.type) for f in t.schema] == ["int32", "date32[day]", "double", "date32[day]"]
    assert t["ratio"].to_pylist() == [4.0, 0.1]


@pytest.mark.parametrize("change, why", [
    (lambda d: d.assign(sid=[1, None]), "primary key column sid has nulls"),
    (lambda d: d.assign(sid=[1.5, 2]), "sid"),
    (lambda d: d.assign(date=["not a date", "2024-01-03"]), "date"),
])
def test_arrow_refuses_bad_values(change, why):
    df = pd.DataFrame({"sid": [1, 2], "date": ["2024-01-02", "2024-01-03"], "ratio": [4.0, 0.1],
                       "known_date": ["2024-01-02", "2024-01-03"]})
    with pytest.raises(SchemaError, match=why):
        TABLES["splits"].arrow(change(df))


def test_error_messages_are_chinese_and_specific():
    assert "set_holdings is part of the tier-2 API (orders and portfolio)" in str(NotSupported("set_holdings", 2))
    assert "tier-3" in str(NotSupported("add_option", 3))

    class Check:
        def __init__(self, level, ok, detail):
            self.level, self.ok, self.detail = level, ok, detail

    e = DataCheckFailed([Check("warn", False, "warning"), Check("block", False, "SPY has no price today"), Check("block", True, "")])
    assert str(e) == "1 blocking check(s) failed: SPY has no price today" and len(e.checks) == 3


# -- migrations and locks --

def test_cli_prints_a_platform_error_with_its_fix_and_no_traceback(monkeypatch, tmp_path, capsys):
    """P4: a QuantLabError reaching the command line is one ✗ line and the → fix, exit 1; anything else stays a traceback (a bug)."""
    monkeypatch.setenv("QUANTLAB_ENV_FILE", str(tmp_path / "nope.env"))
    assert cli.main(["list"]) == 1
    err = capsys.readouterr().err
    assert "✗ the file QUANTLAB_ENV_FILE points to does not exist" in err and "→ create nope.env" in err
    assert "Traceback" not in err


def test_cli_skips_milestones_that_are_not_there(capsys):
    with pytest.raises(SystemExit) as e:
        cli.main(["--help"])
    assert e.value.code == 0
    out = capsys.readouterr().out
    assert "backtest" in out and "admin" in out and "fixtures" not in out


@pytest.mark.slow
def test_cli_fake_data_info_and_versions(tmp_path, monkeypatch, capsys):
    root = tmp_path / "d"
    monkeypatch.setenv("QUANTLAB_DATA", str(root))
    assert cli.main(["admin", "data", "fake", str(root), "--companies", "20"]) == 0
    assert cli.main(["admin", "data", "fake", str(root)]) == 1           # already exists: not overwritten
    assert cli.main(["data", "info"]) == 0 and cli.main(["data", "versions", str(root)]) == 0
    out = capsys.readouterr().out
    assert "prices_daily" in out and "Fake data: features" in out and "newest here" in out


def test_env_file(tmp_path, monkeypatch):
    """The .env file is the base and real environment variables win; QUANTLAB_ENV_FILE set to empty reads nothing; a missing file raises; passing a dict never reads a file."""
    f = tmp_path / "my.env"
    f.write_text("# comment\n\nQUANTLAB_MODE=cloud\nexport QUANTLAB_DATA_ORIGIN='gs://from-file'\nQUANTLAB_FMP_API_KEY=\"k#1\"\n"
                 "QUANTLAB_API_TOKEN=file-token\nQUANTLAB_DATA = /from-file\nline without equals sign\n", encoding="utf-8")
    assert settings.read_env_file(f) == {"QUANTLAB_MODE": "cloud", "QUANTLAB_DATA_ORIGIN": "gs://from-file", "QUANTLAB_FMP_API_KEY": "k#1",
                                         "QUANTLAB_API_TOKEN": "file-token", "QUANTLAB_DATA": "/from-file"}
    for name in ("QUANTLAB_MODE", "QUANTLAB_DATA_ORIGIN", "QUANTLAB_FMP_API_KEY", "QUANTLAB_DATA"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings, "BASE_FILE", tmp_path / "missing.env")         # this test only looks at the file QUANTLAB_ENV_FILE names
    monkeypatch.setenv("QUANTLAB_ENV_FILE", str(f))
    monkeypatch.setenv("QUANTLAB_API_TOKEN", "real-token")
    s = settings.load()
    assert s.cloud and s.data_origin == "gs://from-file" and s.fmp_api_key == "k#1" and s.data_root == Path("/from-file")
    assert s.api_token == "real-token" and s.env_file == f           # both have it: the environment variable wins
    monkeypatch.setenv("QUANTLAB_API_TOKEN", "")                         # an empty environment variable does not count, fall back to the file
    assert settings.load().api_token == "file-token"
    monkeypatch.setenv("QUANTLAB_ENV_FILE", "")
    s = settings.load()
    assert not s.cloud and s.data_origin is None and s.env_file is None
    monkeypatch.setenv("QUANTLAB_ENV_FILE", str(tmp_path / "nope.env"))
    with pytest.raises(ConfigError, match="does not exist"):
        settings.load()
    assert settings.load({"QUANTLAB_ENV_FILE": str(f)}).data_origin is None      # pass a dict: no file is read


def test_env_is_the_base_and_env_prod_goes_on_top(tmp_path, monkeypatch):
    """.env is the base, the file QUANTLAB_ENV_FILE points to (~/.config/quantlab/prod.env) overrides it, and empty values in files do not override."""
    mine, prod = tmp_path / ".env", tmp_path / "prod.env"
    mine.write_text("QUANTLAB_API_TOKEN=member\nQUANTLAB_READ_TOKEN=r\n")
    prod.write_text("QUANTLAB_API_TOKEN=prod\nQUANTLAB_MODE=cloud\nQUANTLAB_DATA_ORIGIN=gs://b\nQUANTLAB_FMP_API_KEY=k\nQUANTLAB_READ_TOKEN=\n")
    for name in ("QUANTLAB_API_TOKEN", "QUANTLAB_MODE", "QUANTLAB_DATA_ORIGIN", "QUANTLAB_READ_TOKEN", "QUANTLAB_FMP_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings, "BASE_FILE", mine)
    monkeypatch.setattr(settings, "REPO", tmp_path)
    monkeypatch.delenv("QUANTLAB_ENV_FILE")
    s = settings.load()
    assert (s.api_token, s.mode, s.data_origin, s.read_token, s.fmp_api_key, s.env_file) == ("member", "local", None, "r", None, mine)
    monkeypatch.setenv("QUANTLAB_ENV_FILE", str(prod))                    # Allen: switch to the full-rights values explicitly
    s = settings.load()
    assert (s.api_token, s.mode, s.data_origin, s.read_token, s.fmp_api_key, s.env_file) == ("prod", "cloud", "gs://b", "r", "k", prod)
    monkeypatch.setenv("QUANTLAB_ENV_FILE", "")
    assert settings.load().api_token is None                           # set to empty: no file is read
    monkeypatch.delenv("QUANTLAB_ENV_FILE")
    mine.unlink()
    assert settings.load().env_file is None                               # a fresh clone: no file yet
    monkeypatch.setenv("QUANTLAB_API_TOKEN", "other")
    assert settings.load().api_token == "other"             # the environment variable in the terminal wins


def test_mode_and_origin_must_agree(tmp_path):
    """QUANTLAB_MODE is the one switch (2026-12-17): local (the default) has no master copy, cloud needs one. A mismatch, an
    unknown mode or the old https:// data entry stops at load, with the fix, instead of quietly running the other way."""
    assert settings.load({}).mode == "local" and not settings.load({}).cloud
    s = settings.load({"QUANTLAB_MODE": " Cloud ", "QUANTLAB_DATA_ORIGIN": "gs://b"})
    assert s.cloud and s.data_origin == "gs://b"
    refused = [({"QUANTLAB_DATA_ORIGIN": "gs://b"}, "delete QUANTLAB_DATA_ORIGIN"),          # a leftover line on a laptop
               ({"QUANTLAB_DATA_ORIGIN": "https://svc"}, "online data entry is gone"),
               ({"QUANTLAB_MODE": "cloud"}, "needs QUANTLAB_DATA_ORIGIN"),
               ({"QUANTLAB_MODE": "cloud", "QUANTLAB_DATA_ORIGIN": "https://svc"}, "gs://"),
               ({"QUANTLAB_MODE": "prod"}, "must be local or cloud")]
    for env, words in refused:
        with pytest.raises(ConfigError) as e:
            settings.load(env)
        assert words in str(e.value) + (e.value.fix or ""), env
    with pytest.raises(ConfigError):                                    # built by hand too (tests, replace())
        settings.Settings(data_root=tmp_path, data_origin="gs://b")


def test_no_settings_file_is_in_git():
    """The repository is public (2026-12-03): every value lives in .env / ~/.config/quantlab/prod.env, which git ignores; the image has no .env* either
    (.dockerignore is a whitelist). .env.example holds the names only, with no value filled in."""
    import subprocess
    tracked = subprocess.run(["git", "ls-files", ".env*"], cwd=settings.REPO, capture_output=True, text=True, check=True).stdout.split()
    assert tracked == [".env.example"]
    example = settings.read_env_file(settings.REPO / ".env.example")
    assert example == {"QUANTLAB_FMP_API_KEY": ""}
    ignore = (settings.REPO / ".dockerignore").read_text().splitlines()
    assert ignore[[ln.strip() for ln in ignore].index("*")] == "*"
    assert not any(ln.strip().startswith("!") and ".env" in ln for ln in ignore)


def test_tests_never_read_the_env_file():
    """conftest sets QUANTLAB_ENV_FILE to empty: a no-argument load() in tests cannot read the repo's .env."""
    import os
    assert os.environ["QUANTLAB_ENV_FILE"] == "" and settings.load().env_file is None


def test_code_version_on_cloud_run():
    """With no code version configured (or the image default dev), the cloud uses the Cloud Run revision name; if configured explicitly, use that."""
    assert settings.load({"K_REVISION": "api-quant-lab-00003-abc"}).code_version == "api-quant-lab-00003-abc"
    assert settings.load({"QUANTLAB_CODE_VERSION": "dev", "K_REVISION": "api-quant-lab-00003-abc"}).code_version == "api-quant-lab-00003-abc"
    assert settings.load({"QUANTLAB_CODE_VERSION": "abc1234", "K_REVISION": "r"}).code_version == "abc1234"


