"""run_backtest: one strategy, its benchmarks, a report - saved as a run.

    from qf.backtest import run_backtest
    from strategies.sue_large_caps import SueLargeCaps

    run = run_backtest(SueLargeCaps(), "2023-01-01", "2026-08-31")
    print(run.report())            # also written to runs/<id>/report.md

A run records everything needed to tell which code and data made it:
strategy class and params, fill, costs, universe mode, the store's version
and the git commit (with a '+dirty' mark if files were uncommitted).

Every run is also a trial in the registry (runs.py): the report says how many
versions of the strategy have been tried and deflates its Sharpe ratio by
that number.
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
from qf.analytics.stats import deflated_sharpe, nw_t, sharpe_moments
from qf.data.context import Data
from qf.sim.costs import Costs, NoCosts, SizeTier
from qf.runs import Registry, digest, source_hash
from qf.sim.engine import Result, simulate
from qf.strategy.base import Strategy
from qf.strategy.benchmark import HoldUniverse

RUNS = paths.ROOT / "runs"
# The cost models `qf backtest --costs` and the web form offer, by name.
COSTS = {"size": SizeTier, "none": NoCosts}
ENGINES = ("loop", "fast")


@dataclass
class Run:
    id: str
    config: dict
    result: Result
    benchmarks: dict[str, Result]
    french: pd.DataFrame | None
    trials: dict | None = None
    capacity: object | None = None          # sim.capacity.Capacity, when asked for
    analysis: dict | None = None            # analyze(): exposures, attribution, rolling, intervals

    @property
    def monthly(self) -> pd.DataFrame:
        cols = {"strategy": self.result.monthly(), **{k: v.monthly() for k, v in self.benchmarks.items()}}
        return pd.DataFrame(cols)

    def report(self) -> str:
        return R.markdown(self)

    def save(self, root=RUNS) -> str:
        d = root / self.id
        d.mkdir(parents=True, exist_ok=True)
        (d / "run.json").write_text(json.dumps({**self.config, "trials": self.trials}, indent=2, default=str))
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
        for name, df in (self.analysis or {}).items():
            if isinstance(df, pd.DataFrame) and not df.empty:
                out = df.copy()
                out.index = out.index.astype(str)
                out.columns = out.columns.astype(str)
                out.to_parquet(d / f"{name}.parquet")
        (d / "report.md").write_text(self.report())
        (d / "report.html").write_text(self.html())
        return str(d)

    def html(self) -> str:
        from qf.analytics import html
        return html.render(self)


def analyze(run: Run, data: Data) -> dict:
    """Exposures, attribution and intervals against the first benchmark."""
    from qf.analytics import attribution as A
    from qf.analytics import exposures as E
    from qf.analytics import performance as P

    m = run.monthly
    strat, benches = m["strategy"], {k: m[k] for k in m.columns if k != "strategy"}
    out = {"rolling": P.rolling(strat, benches), "confidence": P.confidence(strat, benches),
           "sectors": E.sector_weights(run.result, data), "styles": E.style_exposures(run.result, data)}
    if run.benchmarks:
        name, bench = next(iter(run.benchmarks.items()))
        out["benchmark"] = name
        out["sectors_active"] = E.active(out["sectors"], E.sector_weights(bench, data))
        out["styles_active"] = E.active(out["styles"], E.style_exposures(bench, data))
        parts = A.brinson(run.result, bench, data)
        out["attribution"] = A.summary(parts, strat - benches[name], A.monthly_costs(run.result))
    return out


def code_version() -> str:
    try:
        head = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=paths.ROOT, capture_output=True,
                              text=True, check=True).stdout.strip()
        dirty = subprocess.run(["git", "status", "--porcelain", "qf", "strategies"], cwd=paths.ROOT,
                               capture_output=True, text=True).stdout.strip()
        return head + ("+dirty" if dirty else "")
    except Exception:
        return "unknown"


def results(monthly: pd.DataFrame) -> dict:
    """What the registry keeps of a run: the strategy's monthly Sharpe and its
    shape, and the same for its active return against each benchmark."""
    r = monthly["strategy"].dropna()
    out = {**sharpe_moments(r), "return / year": float((1 + r).prod() ** (12 / len(r)) - 1) if len(r) else None}
    out["sharpe / year"] = out["sharpe"] * 12 ** 0.5
    out["active"] = {}
    for b in monthly.columns.drop("strategy"):
        act = (r - monthly[b].reindex(r.index)).dropna()
        out["active"][b] = {**sharpe_moments(act), "active / month": float(act.mean()), "NW t": nw_t(act)}
    return out


def deflate(res: dict, others: list[dict]) -> dict:
    """The run's Sharpe (and each active information ratio) against every
    other version tried in its family."""
    def one(mine: dict, theirs: list[float]) -> dict:
        d = deflated_sharpe(mine["sharpe"], mine["n"], [*theirs, mine["sharpe"]], mine["skew"], mine["kurtosis"])
        return {**d, "sharpe": mine["sharpe"]}
    out = {"strategy": one(res, [o["sharpe"] for o in others])}
    for b, mine in res["active"].items():
        out[b] = one(mine, [o["active"][b]["sharpe"] for o in others if b in o.get("active", {})])
    return out


def main_first(strategy: Strategy, benchmarks: tuple[str, ...]) -> tuple[str, ...]:
    """The benchmark weighted the way the strategy weights goes first - the
    one the headline, the exposures and the attribution are measured
    against. A size-weighted strategy judged against the equal-weighted pool
    is credited with the size effect itself (roc_large_caps 2023-2026: +1.02%
    a month vs equal, +0.46% vs size)."""
    own = strategy.params.get("weighting")
    return (own, *(b for b in benchmarks if b != own)) if own in benchmarks else tuple(benchmarks)


def hold_etf(symbol: str, result: Result, data: Data) -> Result | None:
    """A reference ETF (SPY) as if bought at the strategy's first fill and
    held, no costs: a market line next to the benchmarks, not one of them -
    it holds other companies than the strategy's universe. None when the
    store has no etf_daily (a store not updated since it was added)."""
    if not data.store.exists("etf_daily"):
        return None
    t = data.table("etf_daily")
    px = t.loc[t["symbol"] == symbol].set_index("date")["adj_close"]
    days = result.daily.index
    first_fill = days[result.daily["turnover"] > 0][0]
    held = px.reindex(days[days >= first_fill])
    if held.isna().any():
        missing = held.index[held.isna()]
        raise ValueError(f"etf_daily has no {symbol} close on {len(missing)} sessions from {missing[0]:%Y-%m-%d} "
                         f"- run: python -m qf data update")
    nav = (held / held.iloc[0]).reindex(days).fillna(1.0)
    daily = pd.DataFrame({"nav": nav, "ret": nav.pct_change().fillna(0.0)})
    return Result(strategy={"name": symbol}, fill=result.fill, costs={"model": "none"}, daily=daily,
                  trades=pd.DataFrame(), targets={result.decisions[0]: pd.Series({symbol: 1.0})})


def run_backtest(strategy: Strategy, start, end, *, costs: Costs | None = None, fill: str | None = None,
                 universe: str = "qf", benchmarks: tuple[str, ...] = ("equal", "size"),
                 etfs: tuple[str, ...] = ("SPY",),
                 data: Data | None = None, save: bool = True, register: bool = True,
                 registry: Registry | None = None, label: str = "", capacity: bool = False,
                 analysis: bool = True, engine: str = "loop", financing=None) -> Run:
    """Benchmarks hold the strategy's own universe, equal- and size-weighted,
    with no costs (an index fund), on the same schedule and fill; the one
    weighted like the strategy comes first (main_first). etfs: market lines
    (SPY) drawn after them, bought at the first fill and held (hold_etf).

    register: write the run into the trial registry (a trial counts whether
    or not its folder is saved). label: a note kept with the entry.
    capacity: also rerun with square-root impact at $100k .. $10B and add
    the table to the report (sim/capacity.py). analysis: exposures,
    attribution, rolling figures and bootstrap intervals (analyze()).
    engine: "loop" (engine.simulate, the reference) or "fast" (sim/fast.py,
    the same numbers on numpy arrays). financing: sim.financing.Financing
    (default: borrow fees by size, Reg T margin, no risk-free rate)."""
    data = data if data is not None else Data(engine=True, universe=universe)
    if data.universe != universe:
        raise ValueError(f"data was loaded with universe={data.universe!r}, not {universe!r}")
    if engine not in ENGINES:
        raise ValueError(f"engine is 'loop' or 'fast', not {engine!r}")
    if engine == "fast":
        from qf.sim.fast import simulate_fast as sim
    else:
        sim = simulate
    result = sim(strategy, data, start, end, costs=costs, fill=fill, financing=financing)
    benches = {f"universe_{w}": sim(HoldUniverse(strategy, w), data, start, end, costs=NoCosts(),
                                    fill=result.fill) for w in main_first(strategy, benchmarks)}
    for symbol in etfs:
        line = hold_etf(symbol, result, data)
        if line is not None:
            benches[symbol] = line
    config = {"strategy": result.strategy, "fill": result.fill, "costs": result.costs,
              "financing": result.financing, "universe": universe,
              "start": str(start), "end": str(end), "decisions": len(result.targets),
              "first_decision": f"{result.decisions[0]:%Y-%m-%d}", "last_decision": f"{result.decisions[-1]:%Y-%m-%d}",
              "benchmarks": list(benches), "data_version": data.store.version(), "code_version": code_version(),
              "created": datetime.now().isoformat(timespec="seconds")}
    short = hashlib.sha1(json.dumps({k: v for k, v in config.items() if k != "created"}, sort_keys=True,
                                    default=str).encode()).hexdigest()[:6]
    run_id = f"{datetime.now():%Y%m%d-%H%M%S}_{strategy.name.replace(':', '-')}_{short}"
    french = data.table("french") if data.store.exists("french") else None
    run = Run(id=run_id, config=config, result=result, benchmarks=benches, french=french)
    if analysis:
        run.analysis = analyze(run, data)
    if capacity:
        from qf.sim.capacity import capacity as cap
        run.capacity = cap(strategy, start, end, fill=result.fill, universe=universe, data=data)

    registry = registry if registry is not None else Registry()
    family = getattr(strategy, "family", None) or strategy.name
    version = digest({"class": result.strategy["class"], "source": source_hash(strategy),
                      "params": result.strategy["params"], "schedule": result.strategy["schedule"],
                      "fill": result.fill, "costs": result.costs, "financing": result.financing,
                      "universe": universe,
                      "start": str(start), "end": str(end),
                      # only when set, so the versions tried before steps 4-5 existed keep their hash
                      **{k: result.strategy[k] for k in ("risk", "execution") if k in result.strategy}})
    res = results(run.monthly)
    others = [e["results"] for e in registry.versions(family) if e["version"] != version]
    if register:
        registry.record({"id": run_id, "kind": "backtest", "family": family, "version": version, "label": label,
                         "config": config, "results": res})
    entries = registry.entries(family, "backtest")
    run.trials = {"family": family, "version": version, "versions": len(others) + 1,
                  "runs": len(entries) + (0 if register else 1),
                  "since": entries[0]["created"][:10] if entries else config["created"][:10],
                  "registered": register, "deflated": deflate(res, others)}
    if save:
        run.save()
    return run
