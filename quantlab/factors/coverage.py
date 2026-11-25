"""因子的覆盖率：最新的月度评级日上，股票池里每个因子不为空的比例（%）。

算一次要读因子表，冷的实例要先从桶里下载一整年的因子表，所以每日流水线建完因子表就算好，
存进库里的 factor_coverage（sql/035），后台因子库页直接读；库里一行都没有时后台现算一次再存进去。
"""
import json
from datetime import date, timedelta

from quantlab.data import calendar as cal
from quantlab.data.portal import DataPortal
from quantlab.data.store import Store


def compute(store: Store, grid: str = "M", as_of: date | None = None) -> tuple[date | None, dict[str, float]]:
    """(评级日, {因子: 覆盖率 %})。因子表还没有时是 (None, {})。
    as_of=None：因子表里最新的那个评级日（要从最新的年份往前找）。
    给了 as_of（流水线刚建完这一天）：as_of 所在月、找不到再上个月的第一个交易日（月度那一行），只读那一年的因子表。"""
    if not store.has("features"):
        return None, {}
    if as_of is None:
        f = DataPortal(store).features(grid=grid)
    else:
        p = DataPortal(store, as_of=as_of)
        f = p.features(on=as_of, grid="D") if grid == "D" else None
        if f is None:
            for month in (as_of.replace(day=1), (as_of.replace(day=1) - timedelta(days=1)).replace(day=1)):
                first = cal.sessions_between(month, month + timedelta(days=10))[0]
                f = p.features(on=first, grid="M")
                if len(f):
                    break
    if f.empty:
        return None, {}
    on = f["date"].iloc[0].date()
    return on, {c: round(100 * float(f[c].notna().mean()), 1) for c in f.columns if f[c].dtype.kind == "f"}


def save(conn, on: date, coverage: dict[str, float], grid: str = "M") -> None:
    conn.execute("""
        insert into factor_coverage (date, grid, coverage) values (%s, %s, %s::jsonb)
        on conflict (date, grid) do update set coverage = excluded.coverage, computed_at = now()""",
                 (on, grid, json.dumps(coverage)))


def latest(conn, grid: str = "M") -> tuple[date | None, dict[str, float]] | None:
    """库里最新的一行 (评级日, 覆盖率)；一行都没有返回 None。"""
    r = conn.execute("select date, coverage from factor_coverage where grid = %s order by date desc limit 1",
                     (grid,)).fetchone()
    return None if r is None else (r["date"], r["coverage"])


def precompute(conn, store: Store, as_of: date | None = None, grid: str = "M") -> int:
    """每日流水线建完 as_of 的因子表后调：那时最新的月度评级日的覆盖率算好存进去。返回存了几个因子；
    因子表还没有、或者库里这一天已经是同样的结果，返回 0。"""
    on, cov = compute(store, grid, as_of)
    if on is None:
        return 0
    r = conn.execute("select coverage from factor_coverage where date = %s and grid = %s", (on, grid)).fetchone()
    if r is not None and r["coverage"] == cov:
        return 0
    save(conn, on, cov, grid)
    return len(cov)
