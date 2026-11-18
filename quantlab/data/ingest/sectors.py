"""行业（sectors 表）：只在值变化时写一行。

来源是 profile 的 sector 和 industry。FMP 只给"现在的"行业，没有历史。所以：
- 一只证券第一次看到行业时，这一行的 date 和 known_date 用证券的 first_date：把现在的值当成它一直以来的值。
  这是已知的偏差（行业很少变，变了的那些在历史上看到的是新值），写在数据目录的说明里。
- 之后每次看到的和已存的最新一行不一样，就加一行，date 和 known_date 是看到的那天。

调用量：profile 逐只证券一次。每日更新轮着查：每个交易日 1/GROUPS 的证券，GROUPS 个交易日轮一遍（约一个月）。
新证券的 profile 在对名单时已经取过了，顺带用上。
"""
from datetime import date

import pandas as pd

from quantlab.contracts.schemas import TABLES

COLUMNS = list(TABLES["sectors"].columns)
GROUPS = 20


def sector_rows(profiles: pd.DataFrame, existing: pd.DataFrame, first_dates: pd.Series, day: date) -> pd.DataFrame:
    """要加进 sectors 的行。纯函数。
    profiles：列 sid、sector、industry（这次看到的）。existing：sectors 表里这些证券已有的行。
    first_dates：sid -> 证券的 first_date（第一次看到时用）。两项都空的 profile 不算。"""
    p = profiles[["sid", "sector", "industry"]].copy()
    for c in ("sector", "industry"):
        p[c] = p[c].where(p[c].notna() & (p[c].astype(str).str.strip() != ""), None)
    p = p[p["sector"].notna() | p["industry"].notna()].drop_duplicates("sid", keep="last")
    if p.empty:
        return pd.DataFrame(columns=COLUMNS)
    latest = (existing.sort_values("date").drop_duplicates("sid", keep="last").set_index("sid")
              if len(existing) else pd.DataFrame(columns=["sector", "industry"]))
    rows = []
    for r in p.itertuples(index=False):
        if r.sid in latest.index:
            old = latest.loc[r.sid]
            if _same(old["sector"], r.sector) and _same(old["industry"], r.industry):
                continue
            when = pd.Timestamp(day)
        else:
            first = first_dates.get(r.sid)
            when = pd.Timestamp(first) if first is not None and not pd.isna(first) else pd.Timestamp(day)
        rows.append({"sid": int(r.sid), "date": when, "sector": r.sector, "industry": r.industry, "known_date": when})
    return pd.DataFrame(rows, columns=COLUMNS)


def due(sids: list[int], turn: int) -> list[int]:
    return [s for s in sids if s % GROUPS == turn % GROUPS]


def _same(a, b) -> bool:
    a = None if a is None or (isinstance(a, float) and pd.isna(a)) else str(a)
    b = None if b is None or (isinstance(b, float) and pd.isna(b)) else str(b)
    return a == b
