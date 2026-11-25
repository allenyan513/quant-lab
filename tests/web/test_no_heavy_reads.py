"""后台的接口不读数据目录里的大表（.claude/rules/web.md 的"后台只读 Neon"）。

冷的实例第一次碰到一张表，会把它全部年份的文件从桶里下载下来（价格 269 MB、市值 161 MB、一年的因子表约 220 MB）。
2026-11-25 复核页、因子库页、评级日页一打开就要十几到几十秒，就是因为这个。要用到这些表算出来的数，
由每日流水线算好存进 Neon（data_flags、company_snapshots、factor_coverage），接口直接读。

这里把流水线要存的先存好，然后挨个调后台的 GET 接口（和 test_shapes.py 同一份清单），记下每个接口碰了哪些大表。
"""
import pytest

from quantlab.data.store import Store
from quantlab.factors import coverage
from quantlab.products.grades import companies

from .test_shapes import endpoints

HEAVY = {"prices_daily", "market_cap", "features", "statements"}
# 一只证券的明细：要看这只证券的原始价格和市值，还在读大表。以后要快，得让存储按年份只下载用到的那几块
DRILLDOWN = {"data_window", "security"}


@pytest.fixture
def touched(monkeypatch):
    """记下这次碰了数据目录里的哪些表（每个文件都经过 Store._local：在本地找，没有就下载）。"""
    seen: set[str] = set()
    real = Store._local

    def spy(self, entry):
        parts = entry["path"].split("/")
        if len(parts) > 1:
            seen.add(parts[1])
        return real(self, entry)

    monkeypatch.setattr(Store, "_local", spy)
    return seen


def test_console_endpoints_do_not_read_heavy_tables(fresh, touched):
    from quantlab.data import quality
    with fresh.connect() as conn:                       # 每日流水线存的那几样
        quality.precompute_flags(conn, fresh.store)
        companies.precompute(conn, fresh.store, fresh.last_day)
        coverage.precompute(conn, fresh.store, fresh.last_day)
    client = fresh.client()
    bad = {}
    for name, path in endpoints(fresh).items():
        touched.clear()
        r = client.get(path)
        assert r.status_code == 200, f"{path}：{r.status_code} {r.text[:200]}"
        heavy = touched & HEAVY
        if heavy and name not in DRILLDOWN:
            bad[path] = sorted(heavy)
    assert bad == {}, f"这些接口读了大表（冷的实例要先下载它们的全部年份），改成读流水线存进 Neon 的：{bad}"
