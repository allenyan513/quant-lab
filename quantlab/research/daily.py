"""How to measure a signal that is rated every day and held only a few days (for short-horizon research).

The monthly ruler (grading.py) takes a "long table" panel; when rating every day and looking at 3 to 14 trading days,
the long table has tens of millions of rows, so this uses wide tables
(rows = trading days, columns = sid) directly. What it measures means the same as the ruler's main metric:

        main     per rating date: share beating SPY among the top 10% by signal (S) - the share for that day's stock pool (percentage points)
        d_main   the same for the bottom 10% by signal (D), also minus the stock pool
        ex_s     mean excess return of S - the pool's (%). A single stock's excess return is capped within +-100%, so a few mispriced names do not decide the result
        ex_d     the same for D
        base     share of the stock pool beating SPY (%)

Point-in-time is the caller's job: row D of signal may only use data up to the D-1 close (usually shift(1) after
computing).
Returns run from the close of day D to the close D + h trading days later, the same rule as panel.py.
"""
import numpy as np
import pandas as pd

from .grading import newey_west_t
from .panel import SPLIT

TOP = 0.1
CAP = 1.0


def top_bottom(signal: pd.DataFrame, universe: pd.DataFrame, px: pd.DataFrame, bench: pd.Series | None, h: int,
               top: float = TOP, min_names: int = 500) -> pd.DataFrame:
    """signal, universe (boolean), px (fully adjusted close): rows are trading days, columns are sid, the three tables
    share rows and columns; bench: close prices of the benchmark.
    bench=None: do not compare with a benchmark, compare with the **median of that day's stock pool** (for trading
    signals: what counts is "where it ranks among all stocks"), and base is then always around 50.
    Returns one row per rating date (see the module docstring). A day with fewer than min_names stocks having both a
    score and an answer is skipped."""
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
        rank = s[i][ok].argsort(kind="stable").argsort(kind="stable")       # 0 = lowest
        k = int(round(n * top))
        hi, lo = rank >= n - k, rank < k
        ex = ex[ok]
        beat, capped = ex > 0, np.clip(ex, -CAP, CAP)
        rows.append((px.index[i], beat[hi].mean() - beat.mean(), beat[lo].mean() - beat.mean(),
                     capped[hi].mean() - capped.mean(), capped[lo].mean() - capped.mean(), beat.mean()))
    out = pd.DataFrame(rows, columns=["date", "main", "d_main", "ex_s", "ex_d", "base"]).set_index("date")
    return out * 100


def summarise(t: pd.DataFrame, h: int) -> dict:
    """Result of top_bottom -> one row of numbers. t uses Newey-West with lag = h (holding periods of adjacent rating
    dates overlap by h-1 days).
    Pass is the same as the ruler: main metric > 0, t >= 2, both segments (before / after 2021) > 0."""
    split = pd.Timestamp(SPLIT)
    old, new = t["main"][t.index < split].mean(), t["main"][t.index >= split].mean()
    r = {"main": t["main"].mean(), "main_t": newey_west_t(t["main"], h), "08-20": old, "21+": new,
         "D": t["d_main"].mean(), "D_t": newey_west_t(t["d_main"], h),
         "ex_S": t["ex_s"].mean(), "ex_S_t": newey_west_t(t["ex_s"], h), "ex_D": t["ex_d"].mean(), "base": t["base"].mean()}
    r["过线"] = bool(r["main"] > 0 and r["main_t"] >= 2 and old > 0 and new > 0)
    return r


def random_baseline(universe: pd.DataFrame, px: pd.DataFrame, bench: pd.Series | None, h: int, draws: int = 300,
                    seed: int = 0, top: float = TOP, min_names: int = 500) -> pd.DataFrame:
    """Random baseline: on each rating date randomly pick 10% as S and another 10% as D, repeated `draws` times. It
    measures the same numbers as top_bottom,
    so "what random picking achieves" can be compared with a model directly. Returns one row per draw: the summarise
    columns, plus S-D and its t."""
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
    arr = {k: np.array(v) * 100 for k, v in cols.items()}                 # rating dates x draws
    rows = []
    for j in range(draws):
        t = pd.DataFrame({k: v[:, j] for k, v in arr.items()}, index=index).assign(base=np.nan)
        r = summarise(t, h)
        spread = t["ex_s"] - t["ex_d"]
        rows.append({**r, "S-D": spread.mean(), "S-D_t": newey_west_t(spread, h)})
    return pd.DataFrame(rows).drop(columns="base")
