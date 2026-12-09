"""Golden results for publishing strategies and the two momentum references (#332 item 66): on the fake data over a fixed
window, each must give the same trades, daily equity, insights and main statistics as tests/engine/golden/<name>.json.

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
REFERENCES = {"momentum_framework", "momentum_top20"}
COVERED = sorted(set(PUBLISHING) | REFERENCES)


def _round(x):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return x
    return int(v) if v.is_integer() else float(f"{v:.6g}")


def summary(run_dir: Path, statistics: dict, *, canonical_trades: bool = False) -> dict:
    """Main statistics, every trade (CSV columns except sid), each daily equity row (all CSV columns), and daily insights.
    One line per row keeps the fixture diff readable; numeric values use the existing six-significant-digit tolerance."""
    trades = []
    f = run_dir / "trades.csv"
    if f.is_file():
        with f.open(newline="", encoding="utf-8") as fh:
            omit = {"sid", "order_id"} if canonical_trades else {"sid"}
            trades = [" ".join(str(_round(row[k])) for k in row if k not in omit) for row in csv.DictReader(fh)]
        if canonical_trades:
            # Momentum uses sets of Symbols (hash seed varies across Python processes): order IDs and row order
            # change even when every fill and equity row matches. Check the full multiset of executed fills instead.
            trades.sort()
    f = run_dir / "equity.csv"
    assert f.is_file(), f"missing equity.csv for golden run {run_dir}"
    with f.open(newline="", encoding="utf-8") as fh:
        equity = [" ".join(str(_round(v)) for v in row.values()) for row in csv.DictReader(fh)]
    insights = {}
    for p in sorted((run_dir / "insights").glob("*.json")):
        rows = json.loads(p.read_text(encoding="utf-8"))["insights"]
        insights[p.stem] = sorted(f"{i['symbol']} {i['direction']} {_round(i.get('magnitude'))}" for i in rows)
    return {"statistics": {k: statistics[k] for k in STATISTICS if k in statistics},
            "trades": trades, "equity": equity, "insights": insights}


def test_every_publishing_strategy_is_here():
    assert PUBLISHING, "no strategy has outputs on: the golden check covers nothing"
    assert REFERENCES <= set(NAMES), "a momentum reference was removed: review golden coverage"
    stale = sorted({p.stem for p in GOLDEN.glob("*.json")} - set(COVERED))
    assert not stale, f"golden files of strategies no longer covered: delete tests/engine/golden/{stale}"


@pytest.mark.slow
@pytest.mark.parametrize("name", COVERED)
def test_results_match_the_golden_file(name, runner, request):
    start, end, params = RUNS.get(name, DEFAULT)
    if (params or {}).get("version") == "t1":
        request.getfixturevalue("fake_models")
    r, out = runner.run(STRATEGIES / name, start, end, params=params, tag="golden")
    assert r.status == "completed", r.error
    got = {"window": [str(start), str(end)], "params": params,
           **summary(out.run_dir, r.statistics, canonical_trades=name in REFERENCES)}
    path = GOLDEN / f"{name}.json"
    if os.environ.get("UPDATE_GOLDEN"):
        GOLDEN.mkdir(exist_ok=True)
        path.write_text(json.dumps(got, indent=1, ensure_ascii=False) + "\n", encoding="utf-8")
    assert path.is_file(), f"no golden file for {name}: UPDATE_GOLDEN=1 uv run pytest tests/engine/test_golden.py"
    want = json.loads(path.read_text(encoding="utf-8"))
    moved = [k for k in got if got[k] != want.get(k)]
    assert not moved, (f"{name}: {moved} differ from tests/engine/golden/{name}.json. If the change is intended, "
                       "UPDATE_GOLDEN=1 uv run pytest tests/engine/test_golden.py and say why in the PR")
