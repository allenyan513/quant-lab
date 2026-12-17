"""ql doctor (quantlab/doctor.py): each problem is named with the command that fixes it; offline only warns."""
from dataclasses import replace
from datetime import timedelta

from quantlab import doctor
from quantlab.cli import main
from quantlab.data.update import updated_through


def by_name(found):
    return {c.name: c for c in found}


def test_no_data_yet_fails_with_the_fix(settings):
    got = by_name(doctor.checks(settings))
    assert got["Data"].level == doctor.FAIL and got["Data"].fix.startswith("uv run ql data update (with your FMP key") and "ql admin data fake" in got["Data"].fix
    assert got["Data source"].level == doctor.OK                       # no master copy: this laptop's data is the only copy


def test_data_here_is_ok_and_old_data_only_warns(settings, fresh_store):
    s = replace(settings, data_root=fresh_store.root)
    through = updated_through(fresh_store)
    assert by_name(doctor.checks(s, today=through))["Data"].level == doctor.OK
    old = by_name(doctor.checks(s, today=through + timedelta(days=doctor.STALE_DAYS + 1)))["Data"]
    assert old.level == doctor.WARN and "days old" in old.detail and old.fix == "uv run ql data update"
    assert by_name(doctor.checks(s))["Features"].level == doctor.OK


def test_ql_doctor_exits_1_on_a_failure(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("QUANTLAB_DATA", str(tmp_path / "empty"))
    assert main(["doctor"]) == 1
    out = capsys.readouterr().out
    assert "✗ Data" in out and "→ uv run ql data update" in out and "problem(s) to fix first" in out


def test_settings_name_the_env_file_when_there_is_no_data_source(settings):
    """No .env (a fresh clone): a warning that says where the file goes and that the FMP key goes in it."""
    got = by_name(doctor.checks(settings))["Settings"]
    assert got.level == doctor.WARN and "no key to pull data from FMP" in got.detail and "QUANTLAB_FMP_API_KEY" in got.fix
    assert doctor._settings_files(replace(settings, fmp_api_key="k")).level == doctor.OK


def test_the_old_data_entry_is_a_setting_to_fix(settings):
    """A .env from before 2026-12-14 still names the https:// data entry: say to delete the line, don't call it offline."""
    got = by_name(doctor.checks(replace(settings, data_origin="https://svc")))["Data source"]
    assert got.level == doctor.FAIL and "gone" in got.detail and "QUANTLAB_DATA_ORIGIN" in got.fix
