"""自己的数据 data/mine/（quantlab/data/mine.py、DataPortal.mine、算法里的 self.mine）。"""
import shutil
from datetime import date, datetime, time

import pandas as pd
import pytest

from quantlab.contracts.errors import QuantLabError
from quantlab.core import NY
from quantlab.data import mine, sync
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store
from quantlab.testing import cases as K


@pytest.fixture
def root(store, tmp_path):
    r = tmp_path / "data"
    shutil.copytree(store.root, r)
    return r


def news():
    """一条新闻 2024-03-04（周一）盘后发的；一份"财报"期末 2024-03-29、2024-04-10 才公布。"""
    return pd.DataFrame({"sid": [K.SPY, K.DIVIDEND_PAYER], "date": ["2024-03-04", "2024-03-29"],
                         "known_date": ["2024-03-04", "2024-04-10"], "score": [0.8, -0.3]})


def test_only_known_rows_are_visible(root):
    mine.save("news", news(), root)
    p = DataPortal(Store(root))
    assert len(p.at(date(2024, 3, 4)).mine("news")) == 0                                   # 周一开盘前：还没发
    assert len(p.at(datetime.combine(date(2024, 3, 4), time(15, 0), NY)).mine("news")) == 0  # 盘中也看不到
    assert p.at(date(2024, 3, 5)).mine("news")["score"].tolist() == [0.8]                  # 第二天能看到
    assert len(p.at(date(2024, 4, 10)).mine("news")) == 1                                   # 期末早就过了，但还没公布
    assert len(p.at(date(2024, 4, 11)).mine("news")) == 2
    got = p.at(date(2024, 4, 11)).mine("news", columns=["score"], sids=[K.DIVIDEND_PAYER])
    assert list(got.columns) == ["date", "sid", "known_date", "score"] and got["sid"].tolist() == [K.DIVIDEND_PAYER]


def test_without_known_date_rows_count_as_known_after_that_close(root):
    mine.save("daily_signal", pd.DataFrame({"date": ["2024-03-04", "2024-03-05"], "x": [1, 2]}), root)
    p = DataPortal(Store(root))
    assert p.at(date(2024, 3, 5)).mine("daily_signal")["x"].tolist() == [1]
    assert p.at(datetime.combine(date(2024, 3, 5), time(16, 0), NY)).mine("daily_signal")["x"].tolist() == [1, 2]


def test_save_checks_the_conventions(root):
    with pytest.raises(QuantLabError, match="date"):
        mine.save("t", pd.DataFrame({"x": [1]}), root)
    with pytest.raises(QuantLabError, match="Table name"):
        mine.save("Bad-Name", pd.DataFrame({"date": ["2024-01-02"]}), root)
    with pytest.raises(QuantLabError, match="sid"):
        mine.save("t", pd.DataFrame({"date": ["2024-01-02"], "sid": [None]}), root)
    with pytest.raises(QuantLabError, match="known_date"):
        mine.save("t", pd.DataFrame({"date": ["2024-01-02"], "known_date": [None]}), root)
    with pytest.raises(FileNotFoundError, match="has no nope"):
        DataPortal(Store(root)).mine("nope")


def test_changed_file_is_reread_and_listed(root):
    p = DataPortal(Store(root))
    mine.save("t", pd.DataFrame({"date": ["2024-01-02"], "v": [1]}), root)
    assert p.mine("t")["v"].tolist() == [1]
    import os
    import time as _t
    _t.sleep(0.01)
    mine.save("t", pd.DataFrame({"date": ["2024-01-02", "2024-01-03"], "v": [1, 2]}), root)
    os.utime(mine.path("t", root), (_t.time() + 5, _t.time() + 5))                       # 保证修改时间变了
    assert p.mine("t")["v"].tolist() == [1, 2]
    assert [(t["name"], t["rows"]) for t in mine.names(root)] == [("t", 2)]


def test_cleaning_old_versions_never_touches_mine(root):
    mine.save("keep", pd.DataFrame({"date": ["2024-01-02"]}), root)
    sync.gc(root, keep_days=0, min_age_days=0, yes=True, now=pd.Timestamp("2030-01-01", tz="UTC").to_pydatetime())
    assert mine.path("keep", root).is_file()


def test_algorithms_read_mine_point_in_time(root, tmp_path):
    from quantlab.engine.api import run_algorithm
    mine.save("news", news(), root)
    proj = tmp_path / "proj"
    proj.mkdir()
    (proj / "main.py").write_text('''from AlgorithmImports import *
class N(QCAlgorithm):
    def initialize(self):
        self.add_equity("SPY")
        self.schedule.on(self.date_rules.every_day(), self.time_rules.at(9, 0), self.look)
    def look(self):
        df = self.mine("news")
        self.log(f"看到 {len(df)} 条 {[s.value for s in df['symbol']]}")
''', encoding="utf-8")
    r = run_algorithm(proj, store=Store(root), start=date(2024, 3, 4), end=date(2024, 3, 5),
                      run_dir=tmp_path / "run", objects_dir=tmp_path / "obj")
    assert r.status == "completed", r.error
    log = (tmp_path / "run" / "log.txt").read_text(encoding="utf-8")
    assert "2024-03-04 09:00:00 [LOG] 看到 0 条" in log and "2024-03-05 09:00:00 [LOG] 看到 1 条 ['SPY']" in log
