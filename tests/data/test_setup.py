"""ql data update (quantlab/jobs/setup.py): the first load in resumable stages, the checks before it, catching up after it.
All on the fake FMP; never the real one."""
from datetime import date

import httpx
import pytest
from fake_fmp import FakeFmp

from quantlab.cli import data as data_cli
from quantlab.core.errors import QuantLabError
from quantlab.core.settings import Settings
from quantlab.data.ingest import BENCHMARKS
from quantlab.data.providers.fmp import provider as fmp
from quantlab.data.store import Store, updated_through
from quantlab.jobs import setup
from quantlab.testing import cases as K

FIRST, LAST = date(2020, 1, 2), date(2023, 12, 29)       # the fake world runs 2019-2024; DELISTED goes on 2023-06-30
YEARS = 3                                                 # 2020-12-28 to LAST
LOAD_CALLS = 1057                                          # what the load stage asks the fake FMP over those years


def quiet(_):
    pass


def test_state_tells_first_resume_fake_and_catch_up(store, tmp_path):
    s = Settings(data_root=tmp_path / "data")
    assert setup.state(s) == "first"
    setup.Progress(tmp_path / "data" / "raw" / "_setup.json", FIRST, LAST).mark("load")
    assert setup.state(s) == "resume"
    assert setup.state(Settings(data_root=store.root)) == "fake"          # make_store's first version says "Fake data"


def test_years_start_the_history_and_the_features_a_year_later():
    setup.check_years(2)
    with pytest.raises(QuantLabError, match="too short") as e:
        setup.check_years(1.5)
    assert "--years 2" in e.value.fix
    assert setup.start_of(5, date(2026, 12, 11)) == date(2021, 12, 11)
    assert setup.features_from(date(2021, 12, 11)) == date(2022, 12, 12)


def test_probe_names_the_endpoint_the_plan_lacks_and_a_history_that_starts_later(store):
    fake = FakeFmp(store, LAST)
    setup.probe(fake.provider(), FIRST)
    fake.spoil["grades"] = lambda q, out: httpx.Response(402, text="Restricted Endpoint")
    with pytest.raises(QuantLabError, match="does not include grades"):
        setup.probe(fake.provider(), FIRST)
    with pytest.raises(QuantLabError, match="no prices for 2010-01-04") as e:
        setup.probe(FakeFmp(store, LAST).provider(), date(2010, 1, 4))   # the fake world starts in 2019, like a short plan
    assert "--years" in e.value.fix


def test_estimate_counts_calls_from_the_listing(store):
    fake = FakeFmp(store, LAST)
    est = setup.estimate(fake.provider(), FIRST, LAST)
    assert est.securities > 70 and est.delisted > 0
    assert est.calls == est.securities * fmp.CALLS_PER_SECURITY + est.delisted * fmp.CALLS_PER_DELISTED + fmp.DELISTED_LIST_CALLS
    long = setup.estimate(fake.provider(), date(2004, 1, 2), LAST)          # 20 years: prices and caps take two windows
    assert long.calls == long.securities * (fmp.CALLS_PER_SECURITY + 2) + long.delisted * (fmp.CALLS_PER_DELISTED + 2) \
        + fmp.DELISTED_LIST_CALLS
    trial = setup.estimate(fake.provider(), FIRST, LAST, only=["AAA"])
    assert trial.securities == len({"AAA", *BENCHMARKS}) and trial.delisted == 0


def test_a_copy_of_a_master_is_not_loaded_from_fmp(store, tmp_path):
    s = Settings(data_root=tmp_path / "data", mode="cloud", data_origin=str(tmp_path / "master"))
    with pytest.raises(QuantLabError, match="QUANTLAB_MODE is cloud"):
        setup.first_load(s, YEARS, LAST, source=FakeFmp(store, LAST).provider(), log=quiet)


def test_the_command_shows_the_estimate_and_fetches_nothing_on_no(store, tmp_path, monkeypatch, capsys):
    s = Settings(data_root=tmp_path / "data", fmp_api_key="fake-key")
    monkeypatch.setattr(setup, "open_source", lambda settings, name=None: FakeFmp(store, LAST).provider())
    monkeypatch.setattr("quantlab.data.load.last_settled_session", lambda now=None: LAST)
    args = type("A", (), {"years": YEARS, "symbols": None, "yes": False})()
    assert data_cli._update(args, s, read=lambda prompt: "n") == 1
    out = capsys.readouterr().out
    assert "FMP calls" in out and "Nothing fetched" in out
    assert not (tmp_path / "data" / "CURRENT").exists()


def test_the_command_needs_a_key(tmp_path):
    args = type("A", (), {"years": None, "symbols": None, "yes": True})()
    with pytest.raises(QuantLabError, match="No FMP key"):
        data_cli._update(args, Settings(data_root=tmp_path / "data", fmp_api_key=""))


@pytest.mark.slow
def test_first_load_runs_every_stage_resumes_and_then_catches_up(store, tmp_path):
    """Stopped in the delisted stage, run again: the load is not repeated; then every stage is there, and catch_up
    moves on."""
    s = Settings(data_root=tmp_path / "data")
    cut = FakeFmp(store, LAST)
    cut.fail_after = LOAD_CALLS                            # the load is done; the delisted list's first page fails
    with pytest.raises(QuantLabError):
        setup.first_load(s, YEARS, LAST, source=cut.provider(), log=quiet)
    p = setup.Progress.read(s.data_root)
    assert "load" in p.done and "delisted" not in p.done and setup.state(s) == "resume"

    again = FakeFmp(store, LAST)
    setup.first_load(s, source=again.provider(), log=quiet)     # the range comes from the progress file
    assert not any(e == "company-screener" for e, _ in again.calls)       # the load stage was skipped
    p = setup.Progress.read(s.data_root)
    assert p.finished and setup.state(s) == "catch_up"
    got = Store(s.data_root)
    assert got.info("calendar")["min_date"] == "2020-12-28" and updated_through(got) == LAST
    assert len(got.read("symbols", where="symbol_fmp = ?", params=[f"C{K.DELISTED:03d}"]))   # gone 2023-06-30: stage 2 added it
    assert len(got.read("delistings")) >= 1
    assert len(got.read("earnings")) and len(got.read("ratings"))
    f = got.info("features")
    assert f["min_date"] == "2021-12-29" and f["max_date"] == "2024-01-02"      # a year after the start, to the next grading day
    assert sorted(p.feature_years) == [2021, 2022, 2023, 2024]

    assert setup.behind(s, date(2024, 1, 5)) and not setup.behind(s, LAST)
    later = FakeFmp(store, date(2024, 1, 8))
    report = setup.catch_up(s, date(2024, 1, 5), source=later.provider(), log=quiet)
    got = Store(s.data_root)
    assert report.day == date(2024, 1, 5) and updated_through(got) == date(2024, 1, 5)
    assert got.info("features")["max_date"] == "2024-01-08" and not setup.behind(s, date(2024, 1, 5))
    assert setup.catch_up(s, date(2024, 1, 5), source=later.provider(), log=quiet) is None        # nothing new: no update
