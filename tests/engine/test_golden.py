"""Golden results for the strategies that publish (#332 item 66): every strategy with outputs on, run on the fake data over a fixed
window, must give the same trades, insights and main statistics as the file in tests/engine/golden/<name>.json.

An intended change (the engine, a feature, the strategy) rewrites them: `UPDATE_GOLDEN=1 uv run pytest tests/engine/test_golden.py`,
and the PR says why the results moved. An unintended one fails here and shows which part moved, before it reaches anyone's result
files. Numbers are rounded (6 significant digits) so a last-bit difference between machines doesn't count."""
import csv
import json
import os
from pathlib import Path

import pytest
from test_every_strategy import DEFAULT, NAMES, RUNS

from quantlab.engine import strategy_config
from quantlab.engine.api import STRATEGIES

GOLDEN = Path(__file__).parent / "golden"
STATISTICS = ("Total Return", "Annual Return", "Sharpe Ratio", "Max Drawdown", "Fills", "Fees", "Dividends", "End Equity",
              "Turnover (Annual)", "Insight Days")
PUBLISHING = [n for n in NAMES if strategy_config.load(STRATEGIES / n).outputs.enabled]


def _round(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return x
    return int(v) if v.is_integer() else float(f"{v:.6g}")


def summary(run_dir: Path, statistics: dict) -> dict:
    """What a golden file holds, one line per item so a diff reads: the main statistics, every trade (trades.csv's columns but
    sid), and every day's insights ("symbol direction magnitude")."""
    trades = []
    f = run_dir / "trades.csv"
    if f.is_file():
        with f.open(newline="", encoding="utf-8") as fh:
            trades = [" ".join(str(_round(row[k])) for k in row if k != "sid") for row in csv.DictReader(fh)]
    insights = {}
    for p in sorted((run_dir / "insights").glob("*.json")):
        rows = json.loads(p.read_text(encoding="utf-8"))["insights"]
        insights[p.stem] = sorted(f"{i['symbol']} {i['direction']} {_round(i.get('magnitude'))}" for i in rows)
    return {"statistics": {k: statistics[k] for k in STATISTICS if k in statistics}, "trades": trades, "insights": insights}


def test_every_publishing_strategy_is_here():
    assert PUBLISHING, "no strategy has outputs on: the golden check covers nothing"
    stale = sorted({p.stem for p in GOLDEN.glob("*.json")} - set(PUBLISHING))
    assert not stale, f"golden files of strategies that no longer publish: delete tests/engine/golden/{stale}"


@pytest.mark.slow
@pytest.mark.parametrize("name", PUBLISHING)
def test_results_match_the_golden_file(name, runner, request):
    start, end, params = RUNS.get(name, DEFAULT)
    if (params or {}).get("version") == "t1":
        request.getfixturevalue("fake_models")
    r, out = runner.run(STRATEGIES / name, start, end, params=params, tag="golden")
    assert r.status == "completed", r.error
    got = {"window": [str(start), str(end)], "params": params, **summary(out.run_dir, r.statistics)}
    path = GOLDEN / f"{name}.json"
    if os.environ.get("UPDATE_GOLDEN"):
        GOLDEN.mkdir(exist_ok=True)
        path.write_text(json.dumps(got, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    assert path.is_file(), f"no golden file for {name}: UPDATE_GOLDEN=1 uv run pytest tests/engine/test_golden.py"
    want = json.loads(path.read_text(encoding="utf-8"))
    moved = [k for k in got if got[k] != want.get(k)]
    assert not moved, (f"{name}: {moved} differ from tests/engine/golden/{name}.json. If the change is intended, "
                       "UPDATE_GOLDEN=1 uv run pytest tests/engine/test_golden.py and say why in the PR")
