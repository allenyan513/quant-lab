"""Ingest of the Fama-French factors (quantlab/data/ingest/french.py). Samples are hand-written in the real file format; no network."""
import io
import shutil
import zipfile
from datetime import date

import numpy as np
import pandas as pd
import pytest

from quantlab.data.ingest import Context, french
from quantlab.data.quality import run_checks
from quantlab.data.store import Store

FF5_M = """This file was created using the 202608 CRSP database.\r
The 1-month TBill rate data until 202405 are from Ibbotson Associates.\r
\r
,Mkt-RF,SMB,HML,RMW,CMA,RF\r
196306,    1.00,    1.00,    1.00,    1.00,    1.00,    0.20\r
196307,   -0.39,   -0.48,   -0.84,    0.64,   -1.15,    0.27\r
196308,    5.08,   -0.80,    1.72,    0.40,   -0.38,    0.25\r
202608,    2.56,   -0.53,   -3.54,   -4.08,   -2.01,    0.29\r
\r
 Annual Factors: January-December \r
,Mkt-RF,SMB,HML,RMW,CMA,RF\r
  1964,   12.59,    0.52,    9.72,   -2.76,    6.49,    3.54\r
\r
Copyright 2026 Eugene F. Fama and Kenneth R. French\r
"""
MOM_M = """This file was created using the 202608 CRSP database.  It\r
contains a momentum factor\r
Missing data are indicated by -99.99 or -999.\r
\r
,Mom   \r
192701,   -2.00\r
196307,    0.90\r
196308,  -99.99\r
202608,   -5.70\r
\r
Annual Factors:\r
January-December \r
,Mom\r
  1927,  24.52\r
"""
FF5_D = """This file was created using the 202608 CRSP database.\r
\r
,Mkt-RF,SMB,HML,RMW,CMA,RF\r
19630701,   -0.67,    0.00,   -0.34,   -0.01,    0.16,    0.012\r
19630702,    0.79,   -0.26,    0.26,   -0.07,   -0.20,    0.012\r
\r
Copyright 2026 Eugene F. Fama and Kenneth R. French\r
"""
MOM_D = """This file was created using the 202608 CRSP database.\r
\r
,Mom   \r
19261103,    0.56\r
19630701,   -0.23\r
19630702,    0.44\r
"""
TEXTS = {french.FILES[("M", "ff5")]: FF5_M, french.FILES[("M", "mom")]: MOM_M,
         french.FILES[("D", "ff5")]: FF5_D, french.FILES[("D", "mom")]: MOM_D}


def zipped(texts: dict[str, str]):
    """A fake download function: file name -> a zip holding one CSV."""
    def get(name):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr(name.replace("_CSV.zip", ".csv"), texts[name])
        return buf.getvalue()
    return get


def test_parse_monthly_skips_annual_block_and_converts_units():
    d = french.parse(FF5_M)
    assert list(d.columns) == ["mkt_rf", "smb", "hml", "rmw", "cma", "rf"]
    assert list(d.index) == [pd.Timestamp("1963-06-30"), pd.Timestamp("1963-07-31"), pd.Timestamp("1963-08-31"),
                             pd.Timestamp("2026-08-31")]             # month end; the 1964 annual-data row is dropped
    assert d.loc["1963-07-31", "mkt_rf"] == pytest.approx(-0.0039)
    assert d.loc["2026-08-31", "rf"] == pytest.approx(0.0029)


def test_parse_missing_codes_and_header_spaces():
    m = french.parse(MOM_M)
    assert list(m.columns) == ["mom"]                                  # the header "Mom   " has its spaces stripped
    assert np.isnan(m.loc["1963-08-31", "mom"])                        # -99.99 means missing
    d = french.parse(FF5_D)
    assert list(d.index) == [pd.Timestamp("1963-07-01"), pd.Timestamp("1963-07-02")]


def test_parse_rejects_text_without_data():
    with pytest.raises(ValueError):
        french.parse("<html>Not Found</html>")


def test_factor_rows_joins_momentum_and_starts_in_1963_07():
    rows = french.factor_rows(TEXTS)
    m = rows[rows["freq"] == "M"].set_index("date")
    assert list(m.index) == [pd.Timestamp("1963-07-31"), pd.Timestamp("1963-08-31"), pd.Timestamp("2026-08-31")]
    assert m.loc["1963-07-31", "mom"] == pytest.approx(0.009)
    assert m.loc["2026-08-31", "mom"] == pytest.approx(-0.057)
    d = rows[rows["freq"] == "D"].set_index("date")
    assert len(d) == 2 and d.loc["1963-07-02", "mom"] == pytest.approx(0.0044)


def test_new_versions_first_time_then_unchanged_then_revised():
    fresh = french.factor_rows(TEXTS)
    first, changed = french.new_versions(pd.DataFrame(), fresh, date(2026, 9, 21))
    assert len(first) == len(fresh) and (first["version"] == 1).all() and changed == 0
    again, changed = french.new_versions(first, fresh, date(2026, 9, 28))
    assert again.empty and changed == 0                                # no change: write nothing
    revised = fresh.copy()
    revised.loc[(revised["freq"] == "M") & (revised["date"] == "1963-08-31"), "hml"] = 0.02
    out, changed = french.new_versions(first, revised, date(2026, 10, 5))
    assert changed == 1 and len(out) == 1
    assert out.iloc[0]["version"] == 2 and out.iloc[0]["known_date"] == pd.Timestamp("2026-10-05")


def _ingest(store: Store, day: date, texts) -> tuple[str, Context]:
    txn = store.begin("test")
    ctx = Context(store=store, txn=txn, fmp=None, day=day, log=lambda m: None)
    french.ingest(ctx, zipped(texts))
    return txn.commit(), ctx


def test_ingest_writes_versions_and_raw_only_when_something_changed(tmp_path):
    store = Store.init(tmp_path / "d")
    v1, ctx = _ingest(Store(store.root), date(2026, 9, 21), TEXTS)
    s = Store(store.root)
    assert len(s.read("ff_factors")) == 5 and ctx.rows == {"ff_factors": 5}
    assert any(p.startswith("raw/french/ken-french/") for p in s.manifest.get("raw", []))
    v2, ctx = _ingest(s, date(2026, 9, 28), TEXTS)
    assert v2 == v1 and ctx.rows == {}                                  # no change: no new version
    changed = dict(TEXTS)
    changed[french.FILES[("M", "ff5")]] = FF5_M.replace("196308,    5.08", "196308,    5.10")
    _, ctx = _ingest(Store(store.root), date(2026, 10, 5), changed)
    rows = Store(store.root).read("ff_factors", where="freq = 'M' and date = '1963-08-31'")
    assert sorted(rows["version"]) == [1, 2]
    assert ctx.issues and ctx.issues[0]["kind"] == "ff_revised"         # 1/5 of the rows were changed, more than 5%


def test_due_on_first_session_of_week_or_when_missing():
    mon, fri, tue = date(2026, 11, 23), date(2026, 11, 20), date(2026, 11, 24)
    assert french.due(mon, fri, has_table=True)
    assert not french.due(tue, mon, has_table=True)
    assert french.due(tue, mon, has_table=False)


def test_cli_french(tmp_path, capsys, store):
    from quantlab.cli import data as cli
    from quantlab.core.settings import load
    root = tmp_path / "copy"
    shutil.copytree(store.root, root)
    settings = load({"QUANTLAB_DATA": str(root)})
    assert cli._french(None, settings, get=zipped(TEXTS)) == 0
    got = Store(root).read("ff_factors", where="known_date = '2024-12-31' and date < '2000-01-01'")
    assert len(got) == 4                                               # besides the version that came with the fake data, the newly written 1963 rows
    assert "wrote" in capsys.readouterr().out


def test_freshness_check(fresh_store):
    checks = {c.name: c for c in run_checks(fresh_store, date(2025, 1, 2))}
    assert checks["ff.fresh"].ok and checks["ff.fresh"].level == "warn"
    late = {c.name: c for c in run_checks(fresh_store, date(2025, 4, 1))}
    assert not late["ff.fresh"].ok
