"""General ablation tool: add a column and automatically compare with not adding it (confirmed by Allen 2026-11-20).

    from quantlab.research import lab

    r = lab.ablate(add=["sue"], horizon=3)                  # A. a column already in the features table
    r = lab.ablate(add_files=["research/cols/x.py"])        # B / C. columns registered in a file with @lab.column / @lab.market
    r.summary()                                             # baseline, with the addition, difference
    r.figures()                                             # charts for the report

The flow is fixed: on the same panel and the same preset, the baseline features and "baseline features + new column"
each get a rolling training (several seeds per side, averaged),
both sides are measured with the ruler, subtracting rating date by rating date gives paired differences, which are
judged by the rules in compare.py and registered as one study (name = lab_ablate).
The baseline result is cached by "data version + preset + horizon + grid"; next time only the side with the new column
is trained.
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
from ..panel import load_panel
from ..read import open_store
from ..grading import to_evaluation

__all__ = ["ablate", "ablate_panel", "Ablation", "column", "market", "load_file", "PRESETS"]
PRESETS = PR.PRESETS
NAME = "lab_ablate"
CACHE_VERSION = 1                  # bump when the cache format or the training code changes; old caches are voided automatically


@dataclass
class Ablation:
    preset: PR.Preset
    horizon: int
    grid: str
    stock_added: list[str]               # newly added stock columns (A, B)
    market_added: list[str]              # newly added market series (C)
    panel: pd.DataFrame                  # panel rows of the test period (including the new column)
    base_fit: T.Fit
    add_fit: T.Fit
    comparison: CMP.Comparison
    data_version: str = ""
    run_id: str | None = None
    trial: int | None = None             # which ablation this is for this preset and this horizon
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
        from . import report  # lazy: dev dependency (matplotlib), not installed in production
        return report.figures(self)


def ablate(add: Sequence[str] = (), *, add_files: Sequence[str | Path] = (), add_market: Sequence[str] = (),
           horizon: int = 3, preset: str = "binary_v1", grid: str = "M", store: Store | None = None,
           register: bool = True, cache: bool = True, curve: bool = True, settings=None) -> Ablation:
    """Run one ablation. add: a column of the features table, or a prototype column already registered with @column;
    add_files: files using @column / @market;
    add_market: market series already registered with @market. register=False does not register (for tests)."""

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
    from .. import experiments as E  # lazy: loads psycopg
    params = {"preset": p.to_dict(), "horizon": horizon, "grid": grid, "add": stock, "add_market": mkts,
              "sources": sources}
    # Register as a study (kind = study): the database only allows backtest / study / live, and the console research
    # page only lists study. The name lab_ablate belongs to the long-term grade
    with E.study(NAME, params, store=store, settings=settings) as rec:
        r = run()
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
    """Ablation on an existing panel (the core of ablate; tests call it directly). panel is sorted by (date, sid) and
    already has the new columns."""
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


# -- cache of the baseline --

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
    from ..experiments import local_runs  # lazy: loads psycopg
    return sum(1 for r in local_runs(store.root, name=NAME)
               if r.get("params", {}).get("preset", {}).get("name") == preset
               and r.get("params", {}).get("horizon") == horizon)
