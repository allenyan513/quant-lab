"""每天评一次、只持有几天的信号怎么量（短周期研究用）。

月度的尺子（grading.py）吃"长表"的面板；每天评、看 3 到 14 个交易日时，长表有上千万行，所以这里用宽表
（行 = 交易日，列 = sid）直接算。量的东西和尺子的主指标是同一个意思：

    main     每个评级日：信号最高的 10%（S）里跑赢 SPY 的比例 − 当天股票池的（百分点）
    d_main   信号最低的 10%（D）的，同样减去股票池
    ex_s     S 的平均超额收益 − 股票池的（%）。单只的超额收益限制在 ±100% 以内，免得个别错价说了算
    ex_d     D 的
    base     股票池跑赢 SPY 的比例（%）

时点由调用方保证：signal 第 D 行只能用到 D−1 收盘为止的数据（一般是算好以后 shift(1)）。
收益从 D 当天收盘算到 D + h 个交易日的收盘，和 panel.py 的规则一样。
"""
import numpy as np
import pandas as pd

from .grading import newey_west_t
from .panel import SPLIT

TOP = 0.1
CAP = 1.0


def top_bottom(signal: pd.DataFrame, universe: pd.DataFrame, px: pd.DataFrame, bench: pd.Series | None, h: int,
               top: float = TOP, min_names: int = 500) -> pd.DataFrame:
    """signal、universe（布尔）、px（全复权收盘价）：行是交易日、列是 sid，三张表行列相同；bench：基准的收盘价。
    bench=None：不和基准比，和**当天股票池的中位数**比（交易信号用：比的是"在全部股票里排第几"），这时 base 恒为 50 左右。
    返回每个评级日一行（见模块说明）。当天有分数、有答案的股票不到 min_names 只：跳过。"""
    s, u, p = signal.to_numpy(float), universe.to_numpy(bool), px.to_numpy(float)
    b = None if bench is None else bench.to_numpy(float)
    rows = []
    for i in range(len(p) - h):
        ex = p[i + h] / p[i] - 1
        if b is not None:
            ex = ex - (b[i + h] / b[i] - 1)
        ok = u[i] & np.isfinite(s[i]) & np.isfinite(ex)
        n = int(ok.sum())
        if n < min_names:
            continue
        if b is None:
            ex = ex - np.median(ex[ok])
        rank = s[i][ok].argsort(kind="stable").argsort(kind="stable")       # 0 = 最低
        k = int(round(n * top))
        hi, lo = rank >= n - k, rank < k
        ex = ex[ok]
        beat, capped = ex > 0, np.clip(ex, -CAP, CAP)
        rows.append((px.index[i], beat[hi].mean() - beat.mean(), beat[lo].mean() - beat.mean(),
                     capped[hi].mean() - capped.mean(), capped[lo].mean() - capped.mean(), beat.mean()))
    out = pd.DataFrame(rows, columns=["date", "main", "d_main", "ex_s", "ex_d", "base"]).set_index("date")
    return out * 100


def summarise(t: pd.DataFrame, h: int) -> dict:
    """top_bottom 的结果 → 一行数字。t 用 Newey-West，滞后 = h（相邻评级日的持有期重叠 h−1 天）。
    过线和尺子一样：主指标 > 0、t ≥ 2、两段（2021 年前后）都 > 0。"""
    split = pd.Timestamp(SPLIT)
    old, new = t["main"][t.index < split].mean(), t["main"][t.index >= split].mean()
    r = {"main": t["main"].mean(), "main_t": newey_west_t(t["main"], h), "08-20": old, "21+": new,
         "D": t["d_main"].mean(), "D_t": newey_west_t(t["d_main"], h),
         "ex_S": t["ex_s"].mean(), "ex_S_t": newey_west_t(t["ex_s"], h), "ex_D": t["ex_d"].mean(), "base": t["base"].mean()}
    r["过线"] = bool(r["main"] > 0 and r["main_t"] >= 2 and old > 0 and new > 0)
    return r


def random_baseline(universe: pd.DataFrame, px: pd.DataFrame, bench: pd.Series | None, h: int, draws: int = 300,
                    seed: int = 0, top: float = TOP, min_names: int = 500) -> pd.DataFrame:
    """随机基准：每个评级日随机挑 10% 当 S、另外 10% 当 D，重复 draws 次。和 top_bottom 量的是同一批数，
    所以"随便挑能做到多少"可以直接和模型比。返回每次一行：summarise 的那些列，加上 S-D 和它的 t。"""
    rng = np.random.default_rng(seed)
    u, p = universe.to_numpy(bool), px.to_numpy(float)
    b = None if bench is None else bench.to_numpy(float)
    dates, cols = [], {k: [] for k in ("main", "d_main", "ex_s", "ex_d")}
    for i in range(len(p) - h):
        ex = p[i + h] / p[i] - 1
        if b is not None:
            ex = ex - (b[i + h] / b[i] - 1)
        ok = u[i] & np.isfinite(ex)
        n = int(ok.sum())
        if n < min_names:
            continue
        ex = ex[ok]
        if b is None:
            ex = ex - np.median(ex)
        k = int(round(n * top))
        order = np.argpartition(rng.random((draws, n)), [k, n - k], axis=1)
        hi, lo = order[:, :k], order[:, n - k:]
        beat, capped = (ex > 0).astype(float), np.clip(ex, -CAP, CAP)
        dates.append(px.index[i])
        cols["main"].append(beat[hi].mean(axis=1) - beat.mean())
        cols["d_main"].append(beat[lo].mean(axis=1) - beat.mean())
        cols["ex_s"].append(capped[hi].mean(axis=1) - capped.mean())
        cols["ex_d"].append(capped[lo].mean(axis=1) - capped.mean())
    index = pd.DatetimeIndex(dates, name="date")
    arr = {k: np.array(v) * 100 for k, v in cols.items()}                 # 评级日 × 次数
    rows = []
    for j in range(draws):
        t = pd.DataFrame({k: v[:, j] for k, v in arr.items()}, index=index).assign(base=np.nan)
        r = summarise(t, h)
        spread = t["ex_s"] - t["ex_d"]
        rows.append({**r, "S-D": spread.mean(), "S-D_t": newey_west_t(spread, h)})
    return pd.DataFrame(rows).drop(columns="base")
