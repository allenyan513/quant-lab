"""run_backtest: one strategy, its benchmarks, a report - saved as a run.

    from qf.backtest import run_backtest
    from strategies.sue_large_caps import SueLargeCaps

    run = run_backtest(SueLargeCaps(), "2023-01-01", "2026-08-31")
    print(run.report())            # also written to runs/<id>/report.md

A run records everything needed to tell which code and data made it:
strategy class and params, fill, costs, universe mode, the store's version
and the git commit (with a '+dirty' mark if files were uncommitted).
"""

from __future__ import annotations

import hashlib
import json
import subprocess
from dataclasses import dataclass
from datetime import datetime

import pandas as pd

from qf import paths
from qf.analytics import report as R
from qf.data.context import Data
from qf.sim.costs import Costs, NoCosts
from qf.sim.engine import Result, simulate
from qf.strategy.base import Strategy
from qf.strategy.benchmark import HoldUniverse

RUNS = paths.ROOT / "runs"


@dataclass
class Run:
    id: str
    config: dict
    result: Result
    benchmarks: dict[str, Result]
    french: pd.DataFrame | None

    @property
    def monthly(self) -> pd.DataFrame:
        cols = {"strategy": self.result.monthly(), **{k: v.monthly() for k, v in self.benchmarks.items()}}
        return pd.DataFrame(cols)

    def report(self) -> str:
        return R.markdown(self)

    def save(self, root=RUNS) -> str:
        d = root / self.id
        d.mkdir(parents=True, exist_ok=True)
        (d / "run.json").write_text(json.dumps(self.config, indent=2, default=str))
        daily = self.result.daily.rename(columns=lambda c: f"strategy_{c}")
        for k, b in self.benchmarks.items():
            daily[f"{k}_nav"] = b.daily["nav"]
        daily.to_parquet(d / "daily.parquet")
        m = self.monthly
        m.index = m.index.astype(str)
        m.to_parquet(d / "monthly.parquet")
        pd.concat([w.rename("weight").rename_axis("sid").reset_index().assign(date=day)
                   for day, w in self.result.targets.items()]).to_parquet(d / "targets.parquet")
        self.result.trades.to_parquet(d / "trades.parquet")
        (d / "report.md").write_text(self.report())
        return str(d)


def code_version() -> str:
    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=paths.ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "qf", "strategies"], cwd=paths.ROOT,
                               capture_output=True, text=True).stdout.strip()
        return head + ("+dirty" if dirty else "")
    except Exception:
        return "unknown"


def run_backtest(strategy: Strategy, start, end, *, costs: Costs | None = None, fill: str | None = None,
                 universe: str = "qf", benchmarks: tuple[str, ...] = ("equal", "size"),
                 data: Data | None = None, save: bool = True) -> Run:
    """Benchmarks hold the strategy's own universe, equal- and size-weighted,
    with no costs (an index fund), on the same schedule and fill."""
    data = data if data is not None else Data(engine=True, universe=universe)
    if data.universe != universe:
        raise ValueError(f"data was loaded with universe={data.universe!r}, not {universe!r}")
    result = simulate(strategy, data, start, end, costs=costs, fill=fill)
    benches = {f"universe_{w}": simulate(HoldUniverse(strategy, w), data, start, end, costs=NoCosts(),
                                         fill=result.fill) for w in benchmarks}
    config = {"strategy": result.strategy, "fill": result.fill, "costs": result.costs, "universe": universe,
              "start": str(start), "end": str(end), "decisions": len(result.targets),
              "first_decision": f"{result.decisions[0]:%Y-%m-%d}", "last_decision": f"{result.decisions[-1]:%Y-%m-%d}",
              "benchmarks": list(benches), "data_version": data.store.version(), "code_version": code_version(),
              "created": datetime.now().isoformat(timespec="seconds")}
    digest = hashlib.sha1(json.dumps({k: v for k, v in config.items() if k != "created"}, sort_keys=True,
                                     default=str).encode()).hexdigest()[:6]
    run_id = f"{datetime.now():%Y%m%d-%H%M%S}_{strategy.name.replace(':', '-')}_{digest}"
    french = data.table("french") if data.store.exists("french") else None
    run = Run(id=run_id, config=config, result=result, benchmarks=benches, french=french)
    if save:
        run.save()
    return run
