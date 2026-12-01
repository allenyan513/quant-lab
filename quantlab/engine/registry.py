"""Strategies (2026-11-29): a strategy is a folder strategies/<name>/ with a main.py. A site lists the folders in its own code, so a strategy
shows on a laptop as soon as it is written, and online once it is merged into main. Nothing is registered in the database.

    ql new <name> [--description "one line"]     generate strategies/<name>/ (main.py, README.md, config.json)

The folder name is the strategy's name everywhere (site, results, backtests; 2026-12-01: no separate display title). Its config.json
(read only through strategy_config.py) carries author, author_email (ql new takes them from git config user.name / user.email),
description, parameters, and how the platform runs it: outputs, paper_trade, live_trade. Every backtest of the strategy is in
experiments (kind = 'backtest', name = folder name); ql backtest records it, with the code fingerprint of the folder (code_fingerprint).
"""
from __future__ import annotations

import hashlib
import json
import re
import subprocess
from pathlib import Path

from quantlab.contracts.errors import QuantLabError
from quantlab.core import settings as settings_mod

from . import strategy_config

NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
STRATEGIES = settings_mod.REPO / "strategies"
CODE_FILES = (".py",)                 # what the code fingerprint covers, plus config.json's parameters


def check_name(name: str) -> None:
    if not NAME.match(name or ""):
        raise QuantLabError(f"name {name!r} is not allowed: start with a lowercase letter, then only lowercase letters, digits and underscores (e.g. news_sentiment)")


def git_author(cwd: Path | None = None) -> tuple[str, str | None]:
    """The name and email configured in git. Without a name it is an error that explains how to set one."""
    def get(key):
        try:
            out = subprocess.run(["git", "config", key], cwd=cwd or settings_mod.REPO, capture_output=True, text=True,
                                 timeout=5)
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout.strip() or None
    name, email = get("user.name"), get("user.email")
    if not name:
        raise QuantLabError("git has no user name yet: run git config --global user.name \"Your Name\" first (it is recorded as the strategy's author)")
    return name, email


def _config(folder: Path) -> dict:
    try:
        got = json.loads((folder / "config.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return got if isinstance(got, dict) else {}


def info(name: str, root: Path | None = None) -> dict | None:
    """One strategy as the site shows it: {name, description, owner, owner_email, outputs (bool), config_error (why its config.json is
    refused, else None)}; None when strategies/<name>/ has no main.py. A refused config still shows its author and description."""
    if not NAME.match(name or ""):
        return None
    folder = Path(root or STRATEGIES) / name
    if not (folder / "main.py").is_file():
        return None
    try:
        c, error = strategy_config.load(folder), None
    except strategy_config.ConfigError as e:
        raw = _config(folder)
        c = strategy_config.StrategyConfig(name, *(raw.get(k) if isinstance(raw.get(k), str) else None
                                                  for k in ("author", "author_email")),
                                           raw.get("description") if isinstance(raw.get("description"), str) else "")
        error = str(e)
    return {"name": name, "description": c.description, "owner": c.author, "owner_email": c.author_email,
            "outputs": c.outputs.enabled, "config_error": error}


def all_strategies(root: Path | None = None) -> list[dict]:
    """Every strategy in the folder (info of each), by name."""
    base = Path(root or STRATEGIES)
    rows = [info(d.name, base) for d in sorted(base.iterdir()) if d.is_dir()] if base.is_dir() else []
    return [r for r in rows if r is not None]


def code_fingerprint(folder: Path) -> str | None:
    """A fingerprint of a strategy's code: its .py files and config.json's parameters (not its author, description or other sections). A backtest
    records it; a site compares it with its own copy of the folder ("code differs from this site")."""
    folder = Path(folder)
    if not (folder / "main.py").is_file():
        return None
    h = hashlib.sha256()
    for f in sorted(p for p in folder.rglob("*") if p.is_file() and p.suffix in CODE_FILES and "__pycache__" not in p.parts):
        h.update(f.relative_to(folder).as_posix().encode() + b"\0" + f.read_bytes() + b"\0")
    h.update(json.dumps(_config(folder).get("parameters") or {}, sort_keys=True).encode())
    return h.hexdigest()[:12]


# -- Backtest equity curve and engine fingerprint (2026-11-26) --

MAX_POINTS = 1500
ENGINE_FILES = ("brokerage.py", "statistics.py")     # fill rules, fees, slippage, statistics: if they change, backtests are no longer comparable with others'


def engine_fingerprint() -> str:
    """Fingerprint of the two files for fill rules and statistics. A backtest records it; the online service (running main) compares with its own, and a mismatch means the engine changed."""
    import hashlib
    h = hashlib.sha256()
    for name in ENGINE_FILES:
        h.update((Path(__file__).parent / name).read_bytes())
    return h.hexdigest()[:12]


def curve_of(run_dir: Path) -> dict | None:
    """The equity chart in the run directory (charts/Equity.json, drawn by statistics.py) -> {"dates", "strategy", "benchmark"}; when there are many points, sample evenly down to MAX_POINTS
    (always keeping the last day). A backtest that placed no orders has no such chart and returns None."""
    f = Path(run_dir) / "charts" / "Equity.json"
    if not f.is_file():
        return None
    series = json.loads(f.read_text(encoding="utf-8")).get("series", {})
    mine = series.get("Strategy") or []
    if not mine:
        return None
    bench = dict((d, v) for d, v in series.get("Benchmark") or [])
    keep = range(len(mine)) if len(mine) <= MAX_POINTS else sorted(
        {round(i * (len(mine) - 1) / (MAX_POINTS - 1)) for i in range(MAX_POINTS)})
    pts = [mine[i] for i in keep]
    return {"dates": [d for d, _ in pts], "strategy": [v for _, v in pts], "benchmark": [bench.get(d) for d, _ in pts]}


def save_curve(conn, run_id: str, curve: dict) -> None:
    from psycopg.types.json import Jsonb
    conn.execute("insert into backtest_curves (run_id, curve) values (%s, %s) on conflict (run_id) do nothing",
                 (run_id, Jsonb(curve)))


def curves(conn, run_ids: list[str]) -> list[dict]:
    rows = conn.execute("select run_id, curve from backtest_curves where run_id = any(%s)", (list(run_ids),)).fetchall()
    return [{"run_id": r["run_id"], **r["curve"]} for r in rows]


# -- Generate the strategy folder --

def scaffold(name: str, description: str, owner: str, root: Path | None = None, owner_email: str | None = None) -> Path:
    """Generate strategies/<name>/: main.py (a skeleton written in QC's four-step framework, runs as is), README.md, config.json.
    root defaults to STRATEGIES (looked up at call time so tests can replace it)."""
    d = Path(root or STRATEGIES) / name
    if d.exists():
        raise QuantLabError(f"{d} already exists: pick another name")
    d.mkdir(parents=True)
    cls = "".join(p.capitalize() for p in name.split("_")) or "Strategy"
    (d / "main.py").write_text(MAIN.format(cls=cls, name=name, description=description or "(not written yet)"), encoding="utf-8")
    (d / "README.md").write_text(README.format(name=name, owner=owner,
                                               description=description or "(One sentence: how does this strategy make money?)"),
                                 encoding="utf-8")
    (d / "config.json").write_text(json.dumps({"author": owner, "author_email": owner_email, "description": description,
                                               "parameters": {"top": "20", "max_weight": "0.1"}, "outputs": {"enabled": False},
                                               "paper_trade": {"enabled": False}, "live_trade": {"enabled": False}},
                                              ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return d


MAIN = '''# region imports
from AlgorithmImports import *

# endregion


class {cls}Alpha(AlphaModel):
    """Step 1, alpha: on the first trading day of each month, pick the `top` stocks with the strongest momentum
    (the last 12 months, skipping the most recent month) and emit an UP insight for each. Stocks picked last month
    but not this month get a FLAT insight, so portfolio construction sells them.

    Replace this with your own signal. You can read the feature library (algorithm.features), your own data
    (algorithm.mine, the tables in data/mine/) and price history (algorithm.history). You only ever see data
    that was known at that point in time, so you cannot peek into the future by accident."""

    def __init__(self, top: int = 20):
        self.top = top
        self.month = None
        self.held: set = set()

    def update(self, algorithm, data):
        if algorithm.time.month == self.month:
            return []                                  # emit insights once a month
        self.month = algorithm.time.month
        f = algorithm.features(names=["momentum_12_1"], grid="M")
        if f.empty:
            return []
        best = set(f["momentum_12_1"].dropna().nlargest(self.top).index)
        insights = [Insight.price(s, timedelta(days=40), InsightDirection.UP) for s in best]
        insights += [Insight.price(s, timedelta(days=40), InsightDirection.FLAT) for s in self.held - best]
        self.held = best
        return insights


class {cls}(QCAlgorithm):
    """{name}: {description}

    Written in QuantConnect's four-step framework (quantlab/engine/framework.py). Each step is one component,
    so you only swap the piece you want to study:
      1. Alpha                    {cls}Alpha (above)
                                  emits insights: which stocks to be long, and for how long
      2. Portfolio construction   EqualWeightingPortfolioConstructionModel
                                  turns insights into target weights: equal weight
      3. Risk management          MaximumSecurityWeight, MaximumDrawdownPercentPerSecurity
                                  caps each stock at max_weight; sells a stock that is down 25%
      4. Execution                ImmediateExecutionModel
                                  trades to the targets at once (orders fill at the next open)
    The framework runs once a day after the close. Other ready-made components: InsightWeighting /
    ConfidenceWeighting (size by the insight's weight or confidence), MaximumDrawdownPercentPortfolio
    (sell everything on a portfolio drawdown), MaximumUnrealizedProfitPercentPerSecurity (take profit), ...
    To write your own, subclass AlphaModel, PortfolioConstructionModel, RiskManagementModel or ExecutionModel.

    Run it:  uv run ql backtest {name}       (over the dates set in initialize below)
    Parameters (defaults in config.json; override on the command line with --param top=30):
      top          how many stocks to pick
      max_weight   the largest weight one stock may have
    """

    def initialize(self):
        self.set_start_date(2015, 1, 1)                                          # the backtest window: change it here
        self.set_cash(1_000_000)                                                 # (add set_end_date to stop early; default: the last day of data)
        self.set_benchmark("SPY")
        self.add_equity("SPY")
        top = self.get_parameter("top", 20)
        max_weight = self.get_parameter("max_weight", 0.1)
        self.set_alpha({cls}Alpha(top))                                         # 1. alpha
        self.set_portfolio_construction(EqualWeightingPortfolioConstructionModel())  # 2. portfolio construction
        self.add_risk_management(MaximumSecurityWeight(max_weight))              # 3. risk management
        self.add_risk_management(MaximumDrawdownPercentPerSecurity(0.25))
        self.set_execution(ImmediateExecutionModel())                            # 4. execution
'''

README = '''# `{name}`

Author: {owner}

**Conclusion**: (Put this at the top: did it work? Give two or three key numbers: annual return, Sharpe ratio,
max drawdown, excess return over SPY. Write it even if it did not work.)

## How it makes money

{description}

## How it works

(What each of the four steps does: which signal and data the alpha uses, how portfolio construction sizes positions,
what risk management limits, how execution places orders. If you use your own data, say which table in `data/mine/`,
where it comes from, and how its `known_date` is set.)

## Results

```bash
uv run ql backtest {name}
```

(Every backtest is registered automatically and shows up on this strategy's page in the console. Write your reading
of the results here: which periods made money, which lost, and why.)
'''
