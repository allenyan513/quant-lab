"""Strategy registry (2026-11-26, #235): register a strategy before writing it; the console sidebar lists everyone's strategies.

    ql new <name> "<display name>" [--description "one line"]     register in the database (strategy_registry), then generate strategies/<name>/
    ql new <name> "<display name>" --register-only                 the folder already exists (e.g. momentum_top20): only register

The registry lives in the database, not in code: a strategy's code is on each person's branch and may not be merged into main, but once registered it shows up at once in the console both online and locally.
The author is taken from the name and email configured in git (git config user.name / user.email). Every backtest of this strategy is in experiments
(kind = 'backtest', name = strategy name); ql backtest registers it automatically when it finishes.

This is not the same thing as the "rating products" (quantlab/sweetvaluelab/products.py: long-term ratings and short-term signals that feed the website); the console lists the two side by side,
so names must not collide with theirs (RESERVED; deleted once the ratings are handed over to sweetvaluelab).
"""
from __future__ import annotations

import json
import re
import subprocess
from pathlib import Path

from quantlab.contracts.errors import QuantLabError
from quantlab.core import settings as settings_mod

NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
STRATEGIES = settings_mod.REPO / "strategies"
COLUMNS = "name, title, description, owner, owner_email, created_at"
RESERVED = ("grades", "grades_short")      # names of the rating products (quantlab/sweetvaluelab/products.py; checked by tests/test_boundary.py)


def check_name(name: str) -> None:
    if not NAME.match(name or ""):
        raise QuantLabError(f"name {name!r} is not allowed: start with a lowercase letter, then only lowercase letters, digits and underscores (e.g. news_sentiment)")
    if name in RESERVED:
        raise QuantLabError(f"{name} is the name of a grades product; pick another name")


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


def register(conn, name: str, title: str, description: str, owner: str, owner_email: str | None) -> dict:
    """Register a strategy. If the name is already registered it is an error (a registration is never changed)."""
    check_name(name)
    if not title.strip():
        raise QuantLabError("a display name is required (shown in the console)")
    got = conn.execute("select owner from strategy_registry where name = %s", (name,)).fetchone()
    if got:
        raise QuantLabError(f"{name} is already registered by {got['owner']}; pick another name")
    return conn.execute(f"insert into strategy_registry (name, title, description, owner, owner_email) "
                        f"values (%s, %s, %s, %s, %s) returning {COLUMNS}",
                        (name, title.strip(), description.strip(), owner, owner_email)).fetchone()


def all_strategies(conn) -> list[dict]:
    """All registered strategies, with the number of backtests and the time of the latest one. Ordered by registration time."""
    return conn.execute(f"""
        select r.{COLUMNS.replace(', ', ', r.')}, coalesce(b.n, 0)::int as backtests, b.latest
        from strategy_registry r
        left join (select name, count(*) as n, max(started_at) as latest from experiments
                   where kind = 'backtest' group by name) b on b.name = r.name
        order by r.created_at, r.name""").fetchall()


def get(conn, name: str) -> dict | None:
    return conn.execute(f"select {COLUMNS} from strategy_registry where name = %s", (name,)).fetchone()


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

def scaffold(name: str, title: str, description: str, owner: str, root: Path | None = None) -> Path:
    """Generate strategies/<name>/: main.py (a skeleton written in QC's four-step framework, runs as is), README.md, config.json.
    root defaults to STRATEGIES (looked up at call time so tests can replace it)."""
    d = Path(root or STRATEGIES) / name
    if d.exists():
        raise QuantLabError(f"{d} already exists. To register an existing folder only, add --register-only")
    d.mkdir(parents=True)
    cls = "".join(p.capitalize() for p in name.split("_")) or "Strategy"
    (d / "main.py").write_text(MAIN.format(cls=cls, name=name, title=title, description=description or "(not written yet)"), encoding="utf-8")
    (d / "README.md").write_text(README.format(name=name, title=title, owner=owner,
                                               description=description or "(One sentence: how does this strategy make money?)"),
                                 encoding="utf-8")
    (d / "config.json").write_text(json.dumps({"description": title, "parameters": {"top": "20", "max_weight": "0.1"}},
                                              ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return d


MAIN = '''# region imports
from AlgorithmImports import *

# endregion


class {cls}Alpha(AlphaModel):
    """Step 1, alpha: on the first trading day of each month, pick the `top` stocks with the strongest momentum
    (the last 12 months, skipping the most recent month) and emit an UP insight for each. Stocks picked last month
    but not this month get a FLAT insight, so portfolio construction sells them.

    Replace this with your own signal. You can read the factor library (algorithm.features), your own data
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
    """{title}: {description}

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

    Run it:  uv run ql backtest {name} --start 2015-01-01
    Parameters (defaults in config.json; override on the command line with --param top=30):
      top          how many stocks to pick
      max_weight   the largest weight one stock may have
    """

    def initialize(self):
        self.set_start_date(2015, 1, 1)
        self.set_cash(1_000_000)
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

README = '''# {title} (`{name}`)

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
uv run ql backtest {name} --start 2015-01-01
```

(Every backtest is registered automatically and shows up on this strategy's page in the console. Write your reading
of the results here: which periods made money, which lost, and why.)
'''
