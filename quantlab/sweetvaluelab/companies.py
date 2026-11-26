"""评级表每行旁边的公司名、行业、市值：评级日 as_of 开盘前（也就是数据截止那天收盘后）能看到的值。

算一次要读证券、行业和市值表。冷的实例要先从桶里下载市值表的全部年份，所以每日流水线建完因子表就算好，
存进库里的 company_snapshots（sql/034），后台直接读；库里没有的日子（以前的）后台现算一次再存进来。
同一个评级日的结果不会变：DataPortal(store, as_of=评级日) 只看得到当时可知的数据。
"""
import json
from datetime import date

import pandas as pd

from quantlab.data.portal import DataPortal
from quantlab.data.store import Store


def compute(store: Store, as_of: date) -> dict[str, dict]:
    """代码 → {name, sector, market_cap}。DataPortal(store, as_of=评级日) 正好只看到评级用的那些数据。"""
    pt = DataPortal(store, as_of=as_of)
    sec = pt.securities()
    # 同一个代码可能先后属于两只证券（老的退市了、代码给了新的）：还在交易的放后面，覆盖退市的
    sec = sec[sec["symbol_pub"].notna()]
    sec = sec.assign(_dead=sec["last_date"].notna()).sort_values("_dead", ascending=False, kind="stable")
    sectors = pt.sectors(sec.index)["sector"] if store.has("sectors") else pd.Series(dtype=object)
    caps = pt.market_cap(sec.index)["market_cap"] if store.has("market_cap") else pd.Series(dtype=float)
    out = {}
    for sid, row in sec.iterrows():
        out[row["symbol_pub"]] = {"name": _plain(row.get("name")), "sector": _plain(sectors.get(sid)),
                                  "market_cap": _plain(caps.get(sid))}
    return out


def save(conn, as_of: date, companies: dict[str, dict]) -> None:
    conn.execute("""
        insert into company_snapshots (as_of, companies) values (%s, %s::jsonb)
        on conflict (as_of) do update set companies = excluded.companies, computed_at = now()""",
                 (as_of, json.dumps(companies, ensure_ascii=False)))


def load(conn, as_of: date) -> dict[str, dict] | None:
    """库里存着的那一天；没有返回 None。"""
    r = conn.execute("select companies from company_snapshots where as_of = %s", (as_of,)).fetchone()
    return None if r is None else r["companies"]


def precompute(conn, store: Store, as_of: date) -> int:
    """每日流水线建完因子表后调：这一天的还没存就算好存进去。返回存了几只（已经有了返回 0）。"""
    if conn.execute("select 1 from company_snapshots where as_of = %s", (as_of,)).fetchone():
        return 0
    got = compute(store, as_of)
    save(conn, as_of, got)
    return len(got)


def _plain(v):
    if v is None or (isinstance(v, float) and pd.isna(v)) or v is pd.NA:
        return None
    if hasattr(v, "item"):
        v = v.item()
    return None if isinstance(v, float) and v != v else v
