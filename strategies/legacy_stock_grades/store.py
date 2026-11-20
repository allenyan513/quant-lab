"""旧的 store.py（读 QC Object Store 里的数据仓库）的替身（M3 文档 10.1 节）。

旧 model_v3 通过 main.py 的 _with_features 调 store.read(self, "features", columns=["sid", "month", ...], first, last)，
要的是"评级那个月的一行，没有就用上个月的"。这里转到平台的因子表（self.features，月度网格），返回同样的列：
- sid：Symbol.id 的字符串（"QL<sid>"），和 model_v3.snapshot 里的 str(f.symbol.id) 对得上；
- month：年 × 12 + 月 − 1（旧仓库的写法）。
因子表是时点正确的：当时可见的最新一个月度评级日，就是"这个月的，或者这个月还没建好时的上个月"。
"""
import pandas as pd


def month_of(s):
    """'2024-12' -> 2024 * 12 + 11。"""
    s = str(s)
    return int(s[:4]) * 12 + int(s[5:7]) - 1


def month_str(m):
    return f"{m // 12}-{m % 12 + 1:02d}"


def read(qb, table, columns=None, first=None, last=None):
    if table != "features":
        raise NotImplementedError(f"新平台上 store.read 只替身了 features 表，没有 {table!r}")
    names = [c for c in (columns or []) if c not in ("sid", "month")]
    x = qb.features(names=names or None, grid="M", only_universe=False)
    cols = ["sid", "month", *names]
    if x.empty:
        return pd.DataFrame(columns=cols)
    names = names or [c for c in x.columns if c not in ("date", "grid", "known_date")]
    d = pd.Timestamp(x["date"].iloc[0])
    out = pd.DataFrame({"sid": [str(s.id) for s in x.index], "month": d.year * 12 + d.month - 1,
                        **{c: x[c].to_numpy() for c in names}})
    if first:
        out = out[out["month"] >= month_of(first)]
    if last:
        out = out[out["month"] <= month_of(last)]
    return out[[c for c in cols if c in out.columns]].reset_index(drop=True)
