"""ql doctor (quantlab/doctor.py): each problem is named with the command that fixes it; offline and no database only warn."""
from dataclasses import replace
from datetime import timedelta

from quantlab import doctor
from quantlab.cli import main
from quantlab.data.update import updated_through


def by_name(found):
    return {c.name: c for c in found}


def test_no_data_yet_fails_with_the_fix(settings):
    got = by_name(doctor.checks(settings))
    assert got["Data"].level == doctor.FAIL and got["Data"].fix == "uv run ql data pull"
    assert got["Data source"].level == doctor.OK and got["Settings"].level == doctor.WARN     # one warning for one cause


def test_data_here_is_ok_and_old_data_only_warns(settings, fresh_store):
    s = replace(settings, data_root=fresh_store.root)
    through = updated_through(fresh_store)
    assert by_name(doctor.checks(s, today=through))["Data"].level == doctor.OK
    old = by_name(doctor.checks(s, today=through + timedelta(days=doctor.STALE_DAYS + 1)))["Data"]
    assert old.level == doctor.WARN and "days old" in old.detail and old.fix == "uv run ql data pull"
    assert by_name(doctor.checks(s))["Features"].level == doctor.OK


def test_unreachable_database_only_warns(settings, monkeypatch):
    from quantlab.engine import backtest
    assert by_name(doctor.checks(settings))["Database"].level == doctor.OK   # sharing off: the database isn't used at all
    monkeypatch.setattr(backtest, "SHARE", True)
    s = replace(settings, database_url="postgresql://nobody@127.0.0.1:1/none")
    got = by_name(doctor.checks(s))["Database"]
    assert got.level == doctor.WARN and "can't reach it" in got.detail


def test_ql_doctor_exits_1_on_a_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("QUANTLAB_DATA", str(tmp_path / "empty"))
    assert main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "✗ Data" in out and "→ uv run ql data pull" in out and "problem(s) to fix first" in out


def test_settings_name_the_env_file_when_there_is_no_data_source(settings):
    """No .env (a fresh clone): a warning that says where the file goes; the https:// endpoint without its token fails."""
    got = by_name(doctor.checks(settings))["Settings"]
    assert got.level == doctor.WARN and "no address to download the data from" in got.detail and ".env" in got.fix
    no_token = replace(settings, data_origin="https://svc", read_token=None)
    assert doctor._settings_files(no_token).level == doctor.FAIL
    assert doctor._settings_files(replace(settings, data_origin="https://svc", read_token="r")).level == doctor.OK
