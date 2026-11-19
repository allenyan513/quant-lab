"""分析师一致预期（estimates 表）：每天存一份快照。

analyst-estimates 没有历史维度（M0-findings 第 5 条）：每个报告期只有一行"现在的"一致预期，过去的报告期给的是
最后的值。所以历史部分不入库，只从上线那天起每天存我们看到的那一份：date = 抓取的那天，known_date = 同一天。
这样存下来的才是时点正确的，以后能研究"预期怎么修正"。

调用量：逐只证券、季度和年度各一次。全市场每天都取太多，所以轮着取：每个交易日取 1/GROUPS 的证券，
GROUPS 个交易日轮一遍。DataPortal.estimates(on=D) 给的是 D 那天可见的最新一份。
只存报告期末在抓取日前 120 天以后的期（刚结束的一期和将来的），更早的期是"最后的值"，不是预期。
"""
from datetime import date, timedelta

import pandas as pd

from quantlab.contracts.schemas import TABLES
from quantlab.data.fmp import FmpClient

COLUMNS = list(TABLES["estimates"].columns)
GROUPS = 10                      # 每只证券两个星期取一次
LIMIT = {"Q": 16, "A": 6}        # 接口按报告期末倒序给：先是最远的将来。要覆盖到最近的一期，得多要几行
PERIOD = {"Q": "quarter", "A": "annual"}
KEEP_PAST_DAYS = 120


def fetch(fmp: FmpClient, symbols: dict[str, int], day: date) -> tuple[pd.DataFrame, list[str]]:
    """这些证券今天的一致预期快照（季度和年度）。返回 (estimates 的行, 取不到的代码)。每只证券两次调用。"""
    frames, failed = [], set()
    for freq in ("Q", "A"):
        params = [{"symbol": s, "period": PERIOD[freq], "limit": str(LIMIT[freq])} for s in symbols]
        for p, got in fmp.get_many("analyst-estimates", params):
            if got is None:
                failed.add(p["symbol"])
            elif got:
                frames.append(estimate_rows(symbols[p["symbol"]], freq, got, day))
    frames = [f for f in frames if len(f)]
    out = pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=COLUMNS)
    return out, sorted(failed)


def estimate_rows(sid: int, freq: str, rows: list[dict], day: date) -> pd.DataFrame:
    """一只证券一种频率的预期 -> estimates 表的行（date 和 known_date 都是 day）。纯函数。"""
    d = pd.DataFrame(rows)
    if d.empty or "date" not in d:
        return pd.DataFrame(columns=COLUMNS)
    num = lambda c: pd.to_numeric(d[c], errors="coerce") if c in d else pd.Series(float("nan"), index=d.index)   # noqa: E731
    out = pd.DataFrame({"sid": sid, "date": pd.Timestamp(day), "freq": freq,
                        "period_end": pd.to_datetime(d["date"], errors="coerce"),
                        "eps_avg": num("epsAvg"), "eps_high": num("epsHigh"), "eps_low": num("epsLow"),
                        "revenue_avg": num("revenueAvg"),
                        "n_analysts": num("numAnalystsEps").round().astype("Int32"), "known_date": pd.Timestamp(day)})
    keep = out["period_end"].notna() & (out["period_end"] >= pd.Timestamp(day - timedelta(days=KEEP_PAST_DAYS)))
    keep &= out[["eps_avg", "revenue_avg"]].notna().any(axis=1)
    return out[keep].drop_duplicates("period_end").sort_values("period_end")[COLUMNS].reset_index(drop=True)


def due(sids: list[int], turn: int) -> list[int]:
    """今天轮到哪些证券：sid % GROUPS == turn % GROUPS。"""
    return [s for s in sids if s % GROUPS == turn % GROUPS]
