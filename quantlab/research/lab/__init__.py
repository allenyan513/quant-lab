"""通用的消融工具：加一列，自动和不加比（Allen 2026-11-20 确认）。

    from quantlab.research import lab

    r = lab.ablate(add=["sue"], horizon=3)                  # A. features 表里已有的列
    r = lab.ablate(add_files=["research/cols/x.py"])        # B / C. 文件里用 @lab.column / @lab.market 登记的列
    r.summary()                                             # 基准、加了以后、差值
    r.figures()                                             # 报告的图

流程固定（第 4 节）：同一个面板、同一个预设，基准特征和"基准特征 + 新列"各做一遍滚动训练（每边几个种子取平均），
用尺子量两边，逐个评级日相减得到配对差值，按第 5 节的规则判定，登记成一次研究（name = lab_ablate）。
基准的结果按"数据版本 + 预设 + 期限 + 网格"缓存，下次只训练加了新列的一边。
"""
import hashlib
import json
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path

import pandas as pd

from quantlab.data.store import Store

from . import columns as C
from . import compare as CMP
from . import presets as PR
from . import train as T
from .columns import column, load_file, market

__all__ = ["ablate", "ablate_panel", "Ablation", "column", "market", "load_file", "PRESETS"]
PRESETS = PR.PRESETS
NAME = "lab_ablate"
CACHE_VERSION = 1                  # 缓存的格式或训练代码改了就加 1，旧缓存自动作废


@dataclass
class Ablation:
    preset: PR.Preset
    horizon: int
    grid: str
    stock_added: list[str]               # 新加的股票列（A、B）
    market_added: list[str]              # 新加的市场序列（C）
    panel: pd.DataFrame                  # 测试期的面板行（含新列）
    base_fit: T.Fit
    add_fit: T.Fit
    comparison: CMP.Comparison
    data_version: str = ""
    run_id: str | None = None
    trial: int | None = None             # 这个预设、这个期限下的第几次消融
    sources: dict = field(default_factory=dict)

    @property
    def added(self) -> list[str]:
        return self.stock_added + self.market_added

    def headline(self) -> str:
        c = self.comparison
        verdict = "useful" if c.useful else "not useful"
        failed = [k for k, ok in c.rules.items() if not ok]
        trial = f"; ablation #{self.trial} under this preset: the more tries, the less a t of 2 means" if self.trial else ""
        return (f"Add {', '.join(self.added)} ({self.horizon} months, preset {self.preset.name}): {verdict}. "
                f"Main metric {c.base['main']:+.2f} → {c.add['main']:+.2f}, difference {c.diff_mean:+.2f} (t {c.diff_t:.2f}), "
                f"two periods {c.diff_old:+.2f} / {c.diff_new:+.2f}, grade changes {c.add['changed']:.0f}%"
                + (f"; failed: {', '.join(failed)}" if failed else "") + trial)

    def summary(self) -> pd.DataFrame:
        return self.comparison.table()

    def figures(self) -> dict:
        from . import report
        return report.figures(self)


def ablate(add: Sequence[str] = (), *, add_files: Sequence[str | Path] = (), add_market: Sequence[str] = (),
           horizon: int = 3, preset: str = "binary_v1", grid: str = "M", store: Store | None = None,
           register: bool = True, cache: bool = True, curve: bool = True, settings=None) -> Ablation:
    """跑一次消融。add：features 表里的列，或已经用 @column 登记的原型列；add_files：写了 @column / @market 的文件；
    add_market：已经用 @market 登记的市场序列。register=False 不登记（测试用）。"""
    from ..panel import load_panel
    from ..read import open_store

    store = store or open_store()
    p = PR.get(preset)
    stock, mkts = [], list(add_market)
    for f in add_files:
        cols, ms = load_file(f)
        stock += cols
        mkts += ms
    horizons = sorted({horizon, *(h for h in (1, 3) if h <= horizon)})
    panel = load_panel(store, horizons=horizons, grid=grid)
    panel = panel[panel[f"excess_{horizon}m"].notna()].sort_values(["date", "sid"]).reset_index(drop=True)
    cache_dir = store.root / "runs" / "_cache" / "lab" if cache else None
    sources = {}
    for name in add:
        if name in panel.columns:
            sources[name] = "features"
        elif name in C.COLUMNS:
            sources[name] = f"column:{C.source_hash(C.COLUMNS[name])}"
        else:
            raise KeyError(f"{name} is neither a column of the features table nor registered with @column")
        stock.append(name)
    for name in stock:
        if sources.get(name) != "features":
            panel[name] = C.compute_column(store, name, panel, cache_dir)
            sources[name] = f"column:{C.source_hash(C.COLUMNS[name])}"
    for name in mkts:
        if name not in C.MARKETS:
            raise KeyError(f"Market series {name} is not registered with @market")
        panel[name] = C.compute_market(store, name, panel, cache_dir)
        sources[name] = f"market:{C.source_hash(C.MARKETS[name])}"
    stock = list(dict.fromkeys(stock))
    clash = [n for n in stock + mkts if n in p.features]
    if clash:
        raise ValueError(f"{clash} are already baseline features of preset {p.name}: adding them changes nothing")

    def run():
        r = ablate_panel(panel, p, horizon, stock, mkts, cache_dir=cache_dir,
                         cache_key=_cache_key(store, p, horizon, grid), curve=curve)
        r.grid, r.data_version, r.sources = grid, store.version, sources
        return r

    if not register:
        return run()
    from .. import experiments as E
    params = {"preset": p.to_dict(), "horizon": horizon, "grid": grid, "add": stock, "add_market": mkts,
              "sources": sources}
    # 登记成研究（kind = study）：库里只允许 backtest / study / live，后台的研究页也只列 study。名字 lab_ablate 归长期评级
    with E.study(NAME, params, store=store, settings=settings) as rec:
        r = run()
        from ..grading import to_evaluation
        rec.save_evaluation(to_evaluation(r.comparison.add_ev, grid))
        (rec.run_dir / "ablation.json").write_text(json.dumps(
            E._jsonable({**r.comparison.to_dict(), "added": r.added, "sources": sources, "preset": p.name}),
            ensure_ascii=False, allow_nan=False))
        rec.summary = E._jsonable(r.comparison.to_dict())
        r.run_id = rec.run_id
        r.trial = rec.trial or _local_trials(store, p.name, horizon)
    return r


def ablate_panel(panel: pd.DataFrame, preset: PR.Preset, horizon: int, stock: Sequence[str] = (),
                 market: Sequence[str] = (), *, cache_dir: Path | None = None, cache_key: str | None = None,
                 curve: bool = True) -> Ablation:
    """在一个现成的面板上做消融（ablate 的核心；测试直接调它）。panel 按 (date, sid) 排好，已有新列。"""
    base_x = T.design(panel, preset.features)
    add_x = T.design(panel, [*preset.features, *stock], market)
    base_fit = _load_base(cache_dir, cache_key, panel) if cache_key else None
    if base_fit is None:
        base_fit = T.walk_forward(panel, base_x, preset, horizon, curve=curve)
        if cache_key:
            _save_base(cache_dir, cache_key, panel, base_fit)
    add_fit = T.walk_forward(panel, add_x, preset, horizon, curve=curve)
    test = add_fit.score.notna() & base_fit.score.notna()
    comparison = CMP.compare(panel[test], base_fit.score[test], add_fit.score[test], horizon)
    return Ablation(preset, horizon, "", list(stock), list(market), panel[test], base_fit, add_fit, comparison)


# —— 基准的缓存 ——

def _cache_key(store: Store, preset: PR.Preset, horizon: int, grid: str) -> str:
    raw = json.dumps({"v": CACHE_VERSION, "data": store.version, "preset": preset.to_dict(), "h": horizon, "grid": grid},
                     sort_keys=True)
    return hashlib.sha1(raw.encode()).hexdigest()[:16]


def _save_base(cache_dir: Path | None, key: str, panel: pd.DataFrame, fit: T.Fit) -> None:
    if cache_dir is None:
        return
    d = Path(cache_dir) / f"base-{key}"
    d.mkdir(parents=True, exist_ok=True)
    pd.DataFrame({"date": panel["date"], "sid": panel["sid"].astype("int64"), "score": fit.score}).to_parquet(
        d / "score.parquet", index=False)
    fit.importance.rename(columns=str).to_parquet(d / "importance.parquet")
    fit.curve.to_parquet(d / "curve.parquet", index=False)


def _load_base(cache_dir: Path | None, key: str, panel: pd.DataFrame) -> T.Fit | None:
    if cache_dir is None:
        return None
    d = Path(cache_dir) / f"base-{key}"
    if not (d / "score.parquet").exists():
        return None
    s = pd.read_parquet(d / "score.parquet")
    idx = pd.MultiIndex.from_arrays([pd.to_datetime(panel["date"]), panel["sid"].astype("int64")])
    score = s.set_index(["date", "sid"])["score"].reindex(idx)
    imp = pd.read_parquet(d / "importance.parquet")
    imp.index = imp.index.astype(int)
    return T.Fit(score=pd.Series(score.to_numpy(), index=panel.index), importance=imp,
                 curve=pd.read_parquet(d / "curve.parquet"), models=[], last_train=panel.iloc[:0])


def _local_trials(store: Store, preset: str, horizon: int) -> int:
    from ..experiments import local_runs
    return sum(1 for r in local_runs(store.root, name=NAME)
               if r.get("params", {}).get("preset", {}).get("name") == preset
               and r.get("params", {}).get("horizon") == horizon)
