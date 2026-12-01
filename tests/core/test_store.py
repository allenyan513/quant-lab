"""Storage kernel: versions, reads and writes, atomic commit."""
import json
from datetime import date

import pandas as pd
import pytest

from quantlab.contracts.errors import SchemaError, StoreConflict
from quantlab.data import store as store_mod
from quantlab.data.store import Store


def prices(rows):
    """[(sid, date, close)] -> a prices_daily table."""
    return pd.DataFrame([{"sid": s, "date": d, "open": c, "high": c, "low": c, "close": c, "volume": 100.0,
                          "known_date": d} for s, d, c in rows])


def calendar(days):
    return pd.DataFrame({"date": days, "is_half_day": False})


@pytest.fixture
def root(tmp_path):
    Store.init(tmp_path / "d")
    return tmp_path / "d"


def test_init_makes_an_empty_store_and_is_idempotent(root):
    s = Store(root)
    assert s.tables() == [] and not s.has("prices_daily")
    assert Store.init(root).version == s.version
    assert s.read("prices_daily").empty                       # a table in schemas with no data yet: an empty table, columns complete
    assert list(s.read("calendar").columns) == ["date", "is_half_day"]
    assert s.info("prices_daily") == {"rows": 0, "min_date": None, "max_date": None, "files": 0}


def test_not_a_store(tmp_path):
    with pytest.raises(FileNotFoundError, match="is not a data directory"):
        Store(tmp_path)


def test_write_commit_read_back(root):
    s = Store(root)
    txn = s.begin("first")
    txn.write("prices_daily", prices([(1, "2023-12-29", 10.0), (1, "2024-01-02", 11.0), (2, date(2024, 1, 2), 5.0)]))
    version = txn.commit()
    assert version != s.version
    new = Store(root)
    assert new.version == version
    got = new.read("prices_daily", ["sid", "date", "close"], "sid = ?", [1])
    assert got["close"].tolist() == [10.0, 11.0]
    assert got["date"].dtype == "datetime64[ns]"
    assert new.info("prices_daily") == {"rows": 3, "min_date": "2023-12-29", "max_date": "2024-01-02", "files": 2}
    assert sorted(new.manifest["tables"]["prices_daily"]["partitions"]) == ["2023", "2024"]
    assert new.manifest["parent"] == s.version and new.manifest["note"] == "first"


def test_nothing_is_visible_before_commit_and_old_objects_keep_their_version(root):
    old = Store(root)
    txn = old.begin()
    txn.write("calendar", calendar(["2024-01-02"]))
    assert Store(root).read("calendar").empty                 # not committed: others cannot see it
    assert len(txn.preview().read("calendar")) == 1           # the preview can see it
    txn.commit()
    assert len(Store(root).read("calendar")) == 1
    assert old.read("calendar").empty                         # the old object is still the old version
    assert len(Store(root, version=old.version).read("calendar")) == 0


def test_second_commit_from_the_same_version_conflicts(root):
    a, b = Store(root).begin(), Store(root).begin()
    a.write("calendar", calendar(["2024-01-02"]))
    b.write("calendar", calendar(["2024-01-03"]))
    first = a.commit()
    with pytest.raises(StoreConflict):
        b.commit()
    assert Store(root).version == first
    assert Store(root).read("calendar")["date"].dt.strftime("%Y-%m-%d").tolist() == ["2024-01-02"]


@pytest.mark.parametrize("bad, why", [
    (lambda d: d.drop(columns=["close"]), "missing columns"),
    (lambda d: d.assign(extra=1), "unregistered extra columns"),
    (lambda d: pd.concat([d, d]), "duplicate primary key"),
    (lambda d: d.assign(known_date=None), "known_date"),
    (lambda d: d.assign(close="abc"), "close"),
])
def test_schema_errors_change_nothing(root, bad, why):
    s = Store(root)
    txn = s.begin()
    with pytest.raises(SchemaError, match=why):
        txn.write("prices_daily", bad(prices([(1, "2024-01-02", 10.0)])))
    assert txn.commit() == s.version                          # nothing was written: no new version
    assert Store(root).version == s.version


def test_unknown_table(root):
    with pytest.raises(SchemaError, match="Unregistered table"):
        Store(root).begin().write("nope", pd.DataFrame())


def test_same_content_gives_the_same_file(root):
    rows = [(2, "2024-01-03", 5.0), (1, "2024-01-02", 10.0)]
    t1 = Store(root).begin()
    t1.write("prices_daily", prices(rows))
    t1.commit()
    t2 = Store(root).begin()
    t2.write("prices_daily", prices(list(reversed(rows))))    # different row order, same content
    v2 = t2.commit()
    m1, m2 = Store(root).manifest, Store(root, v2).manifest
    assert m1["tables"]["prices_daily"]["partitions"] == m2["tables"]["prices_daily"]["partitions"]


def test_append_merges_by_key_and_rewrites_only_touched_partitions(root):
    t = Store(root).begin()
    t.write("prices_daily", prices([(1, "2023-12-29", 10.0), (1, "2024-01-02", 11.0)]))
    t.commit()
    before = Store(root).manifest["tables"]["prices_daily"]["partitions"]
    t = Store(root).begin()
    t.append("prices_daily", prices([(1, "2024-01-02", 11.5), (1, "2024-01-03", 12.0)]))   # change one row, add one row
    t.commit()
    after = Store(root)
    assert after.read("prices_daily", ["close"], "true order by date")["close"].tolist() == [10.0, 11.5, 12.0]
    parts = after.manifest["tables"]["prices_daily"]["partitions"]
    assert parts["2023"] == before["2023"] and parts["2024"] != before["2024"]


def test_append_twice_in_one_transaction_sees_its_own_writes(root):
    t = Store(root).begin()
    t.append("calendar", calendar(["2024-01-02"]))
    t.append("calendar", calendar(["2024-01-03"]))
    t.commit()
    assert len(Store(root).read("calendar")) == 2


def test_write_with_partition_checks_the_year(root):
    t = Store(root).begin()
    with pytest.raises(SchemaError, match="other years"):
        t.write("prices_daily", prices([(1, "2023-12-29", 10.0)]), partition="2024")


def test_replace_table_drops_other_partitions(root):
    t = Store(root).begin()
    t.write("prices_daily", prices([(1, "2023-12-29", 10.0), (1, "2024-01-02", 11.0)]))
    t.commit()
    t = Store(root).begin()
    t.write("prices_daily", prices([(1, "2024-01-02", 11.0)]), replace_table=True)
    t.commit()
    assert sorted(Store(root).manifest["tables"]["prices_daily"]["partitions"]) == ["2024"]


def test_crash_before_the_switch_leaves_the_old_version(root, monkeypatch):
    s = Store(root)
    txn = s.begin()
    txn.write("calendar", calendar(["2024-01-02"]))
    real = store_mod._put

    def put(path, data, overwrite=False):
        if path.name == "CURRENT":
            raise OSError("power cut")
        real(path, data, overwrite)

    monkeypatch.setattr(store_mod, "_put", put)
    with pytest.raises(OSError):
        txn.commit()
    monkeypatch.undo()
    assert Store(root).version == s.version and Store(root).read("calendar").empty


def test_versions_and_rollback(root):
    first = Store(root).version
    t = Store(root).begin("add calendar")
    t.write("calendar", calendar(["2024-01-02"]))
    second = t.commit()
    listed = Store.versions(root)
    assert [v["version"] for v in listed] == [second, first]
    assert listed[0]["current"] and listed[0]["note"] == "add calendar" and listed[0]["parent"] == first
    Store.rollback(root, first)
    assert Store(root).version == first and Store(root).read("calendar").empty
    with pytest.raises(FileNotFoundError):
        Store.rollback(root, "no such version")


def test_raw_is_recorded_and_abort_removes_it(root):
    t = Store(root).begin()
    t.raw("historical-price-eod/full", [{"symbol": "AAA", "行": 1}, {"symbol": "BBB"}])
    version = t.commit()
    (rel,) = Store(root, version).manifest["raw"]
    assert rel.startswith("raw/fmp/historical-price-eod/full/") and (root / rel).exists()
    import gzip
    lines = [json.loads(x) for x in gzip.decompress((root / rel).read_bytes()).decode().splitlines()]
    assert lines == [{"symbol": "AAA", "行": 1}, {"symbol": "BBB"}]

    t = Store(root).begin()
    t.raw("profile", [{"a": 1}])
    path = root / t._raw[0]
    assert path.exists()
    t.abort()
    assert not path.exists() and Store(root).version == version


def test_closed_transaction_refuses_more_work(root):
    t = Store(root).begin()
    t.abort()
    with pytest.raises(RuntimeError):
        t.write("calendar", calendar(["2024-01-02"]))


def test_open_columns_union_across_partitions(root):
    """features may carry feature columns; when different partitions have different feature columns they are aligned by column name on read."""
    base = {"sid": 1, "grid": "M", "symbol": "A", "company_id": "c", "price": 1.0, "market_cap": 1.0, "adv_60d": 1.0,
            "universe_rank": 1, "in_universe": True, "stmt_age_days": None}
    t = Store(root).begin()
    t.write("features", pd.DataFrame([{**base, "date": "2023-06-01", "known_date": "2023-05-31", "roic": 0.1}]))
    t.write("features", pd.DataFrame([{**base, "date": "2024-06-03", "known_date": "2024-05-31", "roic": 0.2, "sue": 1.5}]))
    t.commit()
    got = Store(root).read("features", where="true order by date")
    assert got["roic"].tolist() == [0.1, 0.2]
    assert pd.isna(got["sue"].iloc[0]) and got["sue"].iloc[1] == 1.5
    assert str(got["stmt_age_days"].dtype) == "Int32" and got["stmt_age_days"].isna().all()


def test_sql_sees_every_table_as_a_view(root):
    t = Store(root).begin()
    t.write("calendar", calendar(["2024-01-02", "2024-01-03"]))
    t.commit()
    got = Store(root).sql("select count(*) as n, max(date) as last from calendar where date >= ?", [date(2024, 1, 3)])
    assert got["n"].iloc[0] == 1 and got["last"].iloc[0] == pd.Timestamp("2024-01-03")
