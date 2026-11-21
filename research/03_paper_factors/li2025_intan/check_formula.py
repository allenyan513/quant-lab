"""第 5 步：拿大量随机数据，对比正式实现（向量化）和笨办法（逐家公司循环 + 正规方程），抄错的当场能看出来。

    uv run python research/03_paper_factors/li2025_intan/check_formula.py

随机数据里特意放进：研发缺失、SG&A 缺失、季度断档、财报太旧、负资产、亏损、收入下降、小行业（退到 sector）、
没有行业的公司。另外加一个手算的例子：SG&A 正好是收入的线性函数时，残差为 0，INTAN = 研发 / 平均总资产。
"""
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path(__file__).parent))
from intan import ITEMS, compute_items, intan_from_items, reference  # noqa: E402

from quantlab.factors.registry import Inputs  # noqa: E402

ON = date(2024, 6, 3)


def fake(seed: int, n: int = 300):
    rng = np.random.default_rng(seed)
    sids = np.arange(1, n + 1)
    industries = [f"ind{k}" for k in range(12)]
    ind = {s: (None if rng.random() < 0.03 else industries[min(int(rng.exponential(3)), 11)]) for s in sids}
    sec = {s: (None if ind[s] is None else f"sec{int(ind[s][3:]) % 3}") for s in sids}
    rows = []
    for s in sids:
        nq = rng.integers(5, 11)
        last_end = pd.Timestamp(ON) - pd.Timedelta(int(rng.choice([40, 70, 100, 250])), unit="D")
        size = np.exp(rng.normal(8, 2))
        for q in range(nq):
            gap = 91 if rng.random() > 0.02 else 120                      # 偶尔断档
            end = last_end - pd.Timedelta(int(q * 91 + (gap - 91) * (q > 3)), unit="D")
            rev = size * rng.lognormal(-1.5, 0.5)
            rows.append({
                "sid": s, "q": q, "period_end": end,
                "revenue": np.nan if rng.random() < 0.01 else rev,
                "sga_expense": np.nan if rng.random() < 0.02 else rev * rng.uniform(0.05, 0.6),
                "rd_expense": np.nan if rng.random() < 0.4 else rev * rng.uniform(0, 0.3),
                "net_income": rev * rng.normal(0.05, 0.2),
                "total_assets": size * (rng.uniform(0.8, 1.2) if rng.random() > 0.01 else -0.1),
            })
    q = pd.DataFrame(rows)
    base = pd.DataFrame(index=pd.Index(sids, name="sid"))
    return q, base, ind, sec


def vectorized(q, base, ind, sec):
    x = Inputs(ON, base, q)
    out = intan_from_items(compute_items(x), pd.Series(ind), pd.Series(sec))
    return out["intan"].dropna()


def main() -> int:
    seeds = range(200)
    worst, n_firms = 0.0, 0
    for seed in seeds:
        q, base, ind, sec = fake(seed)
        a = vectorized(q, base, ind, sec)
        b = pd.Series(reference(q, ON, list(base.index), ind, sec), dtype=float)
        if set(a.index) != set(b.index):
            print(f"种子 {seed}：算得出的公司不一样。只在正式实现里：{sorted(set(a.index) - set(b.index))[:10]}；"
                  f"只在笨办法里：{sorted(set(b.index) - set(a.index))[:10]}")
            return 1
        diff = (a - b.reindex(a.index)).abs().max() if len(a) else 0.0
        worst = max(worst, diff)
        n_firms += len(a)
    print(f"随机数据：{len(seeds)} 组 × 300 家公司，共比对 {n_firms} 个 INTAN，最大差 {worst:.2e}")
    if worst > 1e-9:
        print("对不上")
        return 1

    # 手算的例子：SG&A = 0.2 × 收入 + 常数，研发 = 10/季度，总资产 1000 → INTAN = 40 / 1000 = 0.04
    rows = []
    for s in range(1, 21):
        for k in range(8):
            rev = 100 + 10 * s + k
            rows.append({"sid": s, "q": k, "period_end": (pd.Timestamp("2024-03-31") - pd.DateOffset(months=3 * k)),
                         "revenue": rev, "sga_expense": 0.2 * rev + 5, "rd_expense": 10.0,
                         "net_income": 1.0, "total_assets": 1000.0})
    q = pd.DataFrame(rows)
    q[ITEMS] = q[ITEMS].astype(float)
    base = pd.DataFrame(index=pd.Index(range(1, 21), name="sid"))
    got = vectorized(q, base, {s: "ind" for s in range(1, 21)}, {s: "sec" for s in range(1, 21)})
    assert np.allclose(got, 0.04), got.describe()
    print("手算的例子：SG&A 全是'正常经营'，INTAN = 研发 / 总资产 = 0.04，对上了")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
