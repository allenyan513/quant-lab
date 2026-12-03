"""Strategies (2026-11-29): a strategy is a folder strategies/<name>/ with a main.py. A site lists the folders in its own code, so a strategy
shows on a laptop as soon as it is written, and online once it is merged into main. Nothing is registered in the database.

    ql new <name> [--description "one line"]     generate strategies/<name>/ (main.py, research.ipynb, README.md, config.json)

The folder name is the strategy's name everywhere (site, results, backtests; 2026-12-01: no separate display title). Its config.json
(read only through strategy_config.py) carries author, author_email (ql new takes them from git config user.name / user.email),
description, parameters, and how the platform runs it: outputs, paper_trade, live_trade. Every backtest of the strategy is in
experiments (kind = 'backtest', name = folder name); ql backtest records it, with the code fingerprint of the folder (code_fingerprint).
"""
from __future__ import annotations

import ast
import functools
import hashlib
import json
import re
import subprocess
from pathlib import Path

from quantlab.core import settings as settings_mod
from quantlab.core.errors import QuantLabError

from . import strategy_config

NAME = re.compile(r"^[a-z][a-z0-9_]{0,62}$")
STRATEGIES = settings_mod.REPO / "strategies"
# Fingerprints are "2-<12 hex>" since 2026-12-03 (#332 item 65, #325 item 6). Older ones (12 hex: raw bytes of the .py files and two
# engine files) can't be compared with these: same() says None for them, so old backtests and paper segments aren't flagged.
FORMAT = "2"
NOT_CODE = (".md", ".ipynb")          # a strategy folder's notes and research notebooks; config.json counts only by its parameters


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


def _normalized(path: Path) -> bytes:
    """A file as the fingerprints see it: Python as its syntax tree, so comments, docstrings and layout don't count; anything else
    byte for byte. (The tree's text depends on the Python version: production and laptops both run 3.12, pyproject.toml.)"""
    data = path.read_bytes()
    if path.suffix != ".py":
        return data
    try:
        tree = ast.parse(data)
    except SyntaxError:
        return data
    for node in ast.walk(tree):
        body = getattr(node, "body", None)
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and body \
                and isinstance(body[0], ast.Expr) and isinstance(body[0].value, ast.Constant) and isinstance(body[0].value.value, str):
            node.body = body[1:]
    return ast.dump(tree).encode()


def _digest(root: Path, files):
    """sha256 over each file's path and normalized contents, in path order."""
    h = hashlib.sha256()
    for f in sorted(files):
        h.update(f.relative_to(root).as_posix().encode() + b"\0" + _normalized(f) + b"\0")
    return h


def code_fingerprint(folder: Path) -> str | None:
    """A fingerprint of a strategy's code: every file in its folder (a data file it reads included) and config.json's parameters; not
    comments, docstrings, its notes (.md), its research notebooks (.ipynb), config.json's other sections, or hidden files and caches a laptop leaves there. A backtest
    records it; a site compares it with its own copy of the folder ("code differs from this site"); paper trading starts a new
    segment when it changes."""
    folder = Path(folder)
    if not (folder / "main.py").is_file():
        return None
    files = [p for p in folder.rglob("*") if p.is_file() and p.name != "config.json" and p.suffix not in (*NOT_CODE, ".pyc")
             and not any(part.startswith(".") or part == "__pycache__" for part in p.relative_to(folder).parts)]
    h = _digest(folder, files)
    h.update(json.dumps(_config(folder).get("parameters") or {}, sort_keys=True).encode())
    return f"{FORMAT}-{h.hexdigest()[:12]}"


def same(recorded: str | None, current: str | None) -> bool | None:
    """Whether a recorded fingerprint (code or engine) is the current one; None when that can't be told: nothing recorded, or one in
    the format before FORMAT (Allen 2026-12-03: old backtests and paper segments are not flagged for the change of format)."""
    if not recorded or not current or not recorded.startswith(f"{FORMAT}-"):
        return None
    return recorded == current


# -- Backtest equity curve and engine fingerprint (2026-11-26) --

MAX_POINTS = 1500
ENGINE = Path(__file__).parent
# Engine files that can't change a backtest's trades or statistics: recording the run (backtest.py, results.py, registry.py), the
# command line, notebooks, paper bookkeeping, config parsing, messages. Every other file in quantlab/engine/ is in the engine
# fingerprint, a new one too (#325 item 6: loop.py, framework.py and clock.py changed results without the "engine changed" flag).
NOT_RESULTS = ("__init__.py", "backtest.py", "notify.py", "paper.py", "quantbook.py", "registry.py", "results.py",
               "strategy_config.py", "unsupported.py")


def engine_files() -> list[Path]:
    return sorted(p for p in ENGINE.iterdir() if p.is_file() and p.suffix in (".py", ".csv") and p.name not in NOT_RESULTS)


def engine_fingerprint() -> str:
    """Fingerprint of the engine files that decide results (fills, fees, the clock, the loop, the framework, statistics...). A backtest
    records it; the online service (running main) compares with its own, and a mismatch means the engine changed. Parsing the files
    takes a few MB, so it is worked out once per version of the files (the console asks on every strategy page)."""
    files = engine_files()
    return _engine_digest(str(ENGINE), tuple((p.name, p.stat().st_mtime_ns, p.stat().st_size) for p in files))


@functools.lru_cache(maxsize=4)
def _engine_digest(root: str, stamp: tuple) -> str:
    return f"{FORMAT}-{_digest(Path(root), [Path(root) / name for name, _, _ in stamp]).hexdigest()[:12]}"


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
    """Generate strategies/<name>/: main.py (a skeleton written in QC's four-step framework, runs as is), research.ipynb (a notebook
    to try the idea first, as in a QuantConnect project; not part of the code fingerprint), README.md, config.json.
    root defaults to STRATEGIES (looked up at call time so tests can replace it)."""
    d = Path(root or STRATEGIES) / name
    if d.exists():
        raise QuantLabError(f"{d} already exists: pick another name")
    d.mkdir(parents=True)
    cls = "".join(p.capitalize() for p in name.split("_")) or "Strategy"
    (d / "main.py").write_text(MAIN.format(cls=cls, name=name, description=description or "(not written yet)"), encoding="utf-8")
    (d / "research.ipynb").write_text(json.dumps(notebook(name), ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    (d / "README.md").write_text(README.format(name=name, owner=owner,
                                               description=description or "(One sentence: how does this strategy make money?)"),
                                 encoding="utf-8")
    (d / "config.json").write_text(json.dumps({"author": owner, "author_email": owner_email, "description": description,
                                               "parameters": {"top": "20", "max_weight": "0.1"}, "outputs": {"enabled": False},
                                               "paper_trade": {"enabled": False}, "live_trade": {"enabled": False}},
                                              ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return d


def notebook(name: str, cells: list | None = None, **fill) -> dict:
    """A research notebook for strategies/<name>/ (nbformat 4), as in a QuantConnect project: QuantBook opens the data.
    cells defaults to NOTEBOOK (the ml template: trains the model main.py loads); STUDY is the one a copied strategy gets.
    Each cell's text is filled with .format(name=name, **fill)."""
    def cell(kind, text):
        lines = text.strip("\n").format(name=name, **fill).split("\n")
        c = {"cell_type": kind, "metadata": {}, "source": [line + "\n" for line in lines[:-1]] + lines[-1:]}
        return c if kind == "markdown" else {**c, "execution_count": None, "outputs": []}
    return {"cells": [{"id": f"cell-{i}", **cell(kind, text)} for i, (kind, text) in enumerate(cells or NOTEBOOK, 1)],
            "metadata": {"kernelspec": {"display_name": "Python 3", "language": "python", "name": "python3"},
                         "language_info": {"name": "python"}},
            "nbformat": 4, "nbformat_minor": 5}


NOTEBOOK = [
    ("markdown", """
# {name}: research

**Conclusion**: (write it here once it has run: does the model beat chance on the test years? Copy the three numbers from step 4.)

This notebook trains the model `main.py` trades with, in the steps a machine-learning project takes:

1. **Load and clean** the data: one row per stock per month, six features and the answer
2. **Split by time**: learn from 2010 to November 2023, test on 2024 and after
3. **Train** a model on the training rows only
4. **Evaluate** it on the test rows it never saw
5. **Save** it: `main.py` loads it in the backtest and never retrains it

Run it from the terminal with `uv run ql research {name}` (it saves the outputs into this file), or Run All in Jupyter."""),
    ("code", """
import pickle

from AlgorithmImports import *
from quantlab.research.panel import load_panel
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import accuracy_score, roc_auc_score

qb = QuantBook()          # run in this folder, it opens this strategy's object store: the one main.py reads in a backtest

FEATURES = ["momentum_12_1", "reversal_1m", "low_volatility", "earnings_yield", "roic", "log_cap"]
TRAIN_END = date(2023, 11, 30)     # the last month the model learns from
TEST_START = date(2024, 1, 1)      # the first month it is tested on; the backtest in main.py starts here too"""),
    ("markdown", """
## 1. Load and clean

`load_panel` gives one row per stock on the first trading day of each month: the six features as they were known that day,
and the answer, `beat_1m`: 1 if the stock beat SPY over the next month, 0 if not.
Cleaning: a row is kept only when every feature and the answer are there (a young company has no 12-month momentum yet)."""),
    ("code", """
panel = load_panel(qb.store, horizons=(1,), grid="M", first=date(2010, 1, 1), columns=FEATURES)
data = panel.dropna(subset=FEATURES + ["beat_1m"])
print(f"Loaded {{len(panel):,}} rows; kept {{len(data):,}} with every feature and a known answer")
data[FEATURES + ["beat_1m"]].describe().T.round(3)"""),
    ("markdown", """
## 2. Split by time

Not at random: a random split would let the model learn from months that come after the ones it is tested on, and look
better than it can ever be in real use. The training rows end in November 2023 (their answers are known by the end of
December); December 2023 is left out as a gap, so no answer the model learned from reaches into the test months."""),
    ("code", """
train = data[data["date"] <= pd.Timestamp(TRAIN_END)]
test = data[data["date"] >= pd.Timestamp(TEST_START)]
print(f"Train: {{len(train):,}} rows, {{train['date'].min():%Y-%m}} to {{train['date'].max():%Y-%m}}")
print(f"Test:  {{len(test):,}} rows, {{test['date'].min():%Y-%m}} to {{test['date'].max():%Y-%m}}")"""),
    ("markdown", """
## 3. Train

A gradient-boosted tree classifier: a few hundred small decision trees, each one fixing what the trees before it got
wrong. Shallow trees (depth 3) and a small learning rate keep it from memorising the training months."""),
    ("code", """
model = HistGradientBoostingClassifier(max_depth=3, learning_rate=0.05, max_iter=200, random_state=0)
model.fit(train[FEATURES], train["beat_1m"].astype(int))
print(f"Trained on {{len(train):,}} rows and {{len(FEATURES)}} features")"""),
    ("markdown", """
## 4. Evaluate on the test years

Three numbers, from the plainest to the one the strategy lives on:
- **Accuracy** against the base rate: always guessing the more common answer already scores the base rate.
- **ROC AUC**: how well the model ranks winners above losers; 0.5 is a coin toss.
- **Top 20 each month**: what `main.py` buys. Their average return over SPY, against all the stocks'."""),
    ("code", """
y = test["beat_1m"].astype(int)
p = model.predict_proba(test[FEATURES])[:, 1]
base = max(y.mean(), 1 - y.mean())
top = test.assign(p=p).sort_values("p", ascending=False).groupby("date").head(20)
print(f"Accuracy {{accuracy_score(y, p > 0.5):.3f}}  (guessing the common answer: {{base:.3f}})")
print(f"ROC AUC  {{roc_auc_score(y, p):.3f}}  (0.5 = chance)")
print(f"Top 20 each month: {{top['excess_1m'].mean():+.2%}} a month over SPY; all stocks: {{test['excess_1m'].mean():+.2%}}")"""),
    ("markdown", """
## 5. Save the model

Into this strategy's object store, with the features it needs and the last month it learned from. `main.py` reads it
back in `initialize()`; the backtest loads it and never retrains it."""),
    ("code", """
saved = {{"model": model, "features": FEATURES, "trained_through": TRAIN_END, "test_start": TEST_START}}
qb.object_store.save("model.pkl", pickle.dumps(saved))
print(f"Saved model.pkl to {{qb.object_store.get_file_path('model.pkl')}}")
print("Next: uv run ql backtest {name}")"""),
]


# The notebook a copied strategy gets when the original has none (ql new --template <strategy>, 2026-12-03). It studies the
# features the strategy reads, split by time, and saves nothing: main.py keeps scoring the way it did.
STUDY = [
    ("markdown", """
# {name}: research

**Conclusion**: (write it here once it has run: which features ranked stocks well in the test years, and does that agree
with what `main.py` does?)

`{name}` started as a copy of `{template}`. This notebook studies its idea; it changes nothing in the backtest (`main.py`
reads nothing from here):

1. **Load** the features this strategy reads: one row per stock per month, and what each stock did the next month
2. **Split by time**: the years before 2024, and 2024 on
3. **Measure** each feature: did stocks it ranked higher do better the next month, before 2024 and after?
4. **Try your idea**: a new feature, a filter, a model

Run it from the terminal with `uv run ql research {name}` (it saves the outputs into this file), or Run All in Jupyter."""),
    ("code", """
import json
from pathlib import Path

from AlgorithmImports import *
from quantlab import models
from quantlab.research.panel import load_panel

qb = QuantBook()          # run in this folder, it opens this strategy's object store: the one main.py reads in a backtest

params = json.loads(Path("config.json").read_text(encoding="utf-8")).get("parameters", {{}})
FEATURES = ["momentum_12_1", "reversal_1m", "low_volatility", "earnings_yield", "roic", "log_cap"]
if params.get("version"):                      # the strategy scores with a frozen model: study the features that model reads
    FEATURES = list(models.get(params["version"]).FEATURES)
SPLIT = date(2024, 1, 1)
print(f"Parameters: {{params}}")
print(f"Features ({{len(FEATURES)}}): {{', '.join(FEATURES)}}")"""),
    ("markdown", """
## 1. Load

`load_panel` gives one row per stock on the first trading day of each month: the features as they were known that day,
and `excess_1m`, how much the stock beat (or trailed) SPY over the next month. That return is the answer: research may
look ahead to it, a strategy never can."""),
    ("code", """
data = load_panel(qb.store, horizons=(1,), grid="M", first=date(2010, 1, 1), columns=FEATURES).dropna(subset=["excess_1m"])
print(f"{{len(data):,}} rows, {{data['date'].min():%Y-%m}} to {{data['date'].max():%Y-%m}}")
data[FEATURES].describe().T.round(3)"""),
    ("markdown", """
## 2. Split by time

Before 2024 and from 2024 on. A feature that only worked in the early years is a warning: the later years are the ones a
strategy would have traded."""),
    ("code", """
before = data[data["date"] < pd.Timestamp(SPLIT)]
after = data[data["date"] >= pd.Timestamp(SPLIT)]
print(f"Before 2024: {{len(before):,}} rows;  2024 on: {{len(after):,}} rows")"""),
    ("markdown", """
## 3. Measure each feature

The rank correlation, each month, between a feature and the next month's return over SPY (the information coefficient):
+1 if the stocks it ranked highest always did best, 0 if it says nothing, negative if higher was worse. Its average over
the months is the column below; a few hundredths is already a useful signal."""),
    ("code", """
def ic(rows, feature):
    monthly = rows.dropna(subset=[feature]).groupby("date").apply(
        lambda g: g[feature].rank().corr(g["excess_1m"].rank()), include_groups=False)
    return monthly.mean()


table = pd.DataFrame({{"before 2024": [ic(before, f) for f in FEATURES], "2024 on": [ic(after, f) for f in FEATURES]}},
                     index=FEATURES)
print("Average monthly rank correlation with the next month's return over SPY:")
print(table.round(3).to_string())"""),
    ("markdown", """
## 4. Try your idea

Add cells here: another feature from the features table, a filter (only large companies, only one sector), or a model
trained on the years before 2024 and tested on 2024 on, as the `ml` template's notebook does. To use what you find in a
backtest, write it into `main.py`, or save it with `qb.object_store.save(...)` and read it there with `self.object_store`."""),
]


MAIN = '''# region imports
import pickle

from AlgorithmImports import *

# endregion

MODEL = "model.pkl"           # research.ipynb trains the model and saves it under this key in this strategy's object store


class {cls}Alpha(AlphaModel):
    """Step 1, alpha: on the first trading day of each month, the model research.ipynb trained gives every stock the
    chance that it beats SPY over the next month; the `top` most likely get an UP insight. Stocks picked last month but
    not this month get a FLAT insight, so portfolio construction sells them.

    The features are read as they were known that day (algorithm.features), so the model never sees the future."""

    def __init__(self, model, features: list, top: int = 20):
        self.model, self.features, self.top = model, features, top
        self.month = None
        self.held: set = set()

    def update(self, algorithm, data):
        if algorithm.time.month == self.month:
            return []                                  # emit insights once a month
        self.month = algorithm.time.month
        f = algorithm.features(names=self.features, grid="M").dropna()
        if f.empty:
            return []
        chance = pd.Series(self.model.predict_proba(f[self.features])[:, 1], index=f.index)
        best = set(chance.nlargest(self.top).index)
        insights = [Insight.price(s, timedelta(days=40), InsightDirection.UP) for s in best]
        insights += [Insight.price(s, timedelta(days=40), InsightDirection.FLAT) for s in self.held - best]
        self.held = best
        return insights


class {cls}(QCAlgorithm):
    """{name}: {description}

    The model comes from research.ipynb (uv run ql research {name}): this file only loads it, it never trains.
    Written in QuantConnect's four-step framework (quantlab/engine/framework.py), one component per step:
      1. Alpha                    {cls}Alpha (above): the model's top picks each month
      2. Portfolio construction   EqualWeightingPortfolioConstructionModel: equal weight
      3. Risk management          MaximumSecurityWeight, MaximumDrawdownPercentPerSecurity:
                                  caps each stock at max_weight; sells a stock that is down 25%
      4. Execution                ImmediateExecutionModel: trades to the targets (orders fill at the next open)

    Run it:  uv run ql backtest {name}
    Parameters (defaults in config.json; override on the command line with --param top=30):
      top          how many stocks to pick
      max_weight   the largest weight one stock may have
    """

    def initialize(self):
        if not self.object_store.contains_key(MODEL):
            raise FileNotFoundError(f"No {{MODEL}} yet: run `uv run ql research {name}` first (research.ipynb trains and saves it)")
        saved = pickle.loads(self.object_store.read_bytes(MODEL))
        # Test only on months the model never learned from: starting earlier would grade it on its own homework.
        self.set_start_date(2024, 1, 1)                                          # the backtest window: change it here
        if saved["trained_through"] >= self.start_date.date():
            raise ValueError(f"The model learned from data up to {{saved['trained_through']}}: start the backtest after that")
        self.set_cash(1_000_000)                                                 # (add set_end_date to stop early; default: the last day of data)
        self.set_benchmark("SPY")
        self.add_equity("SPY")
        top = self.get_parameter("top", 20)
        max_weight = self.get_parameter("max_weight", 0.1)
        self.set_alpha({cls}Alpha(saved["model"], saved["features"], top))     # 1. alpha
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
uv run ql research {name}      # train the model (research.ipynb), it prints the test-set numbers
uv run ql backtest {name}      # trade with it from 2024: statistics here, the full report in report.html
```

(Write your reading of the results here: what the model scored on the test years, which months made money, which lost,
and why.)
'''
