"""Every strategy folder, run on the fake data: it trades or emits, and changing the future changes nothing (#332 item 60).

For each folder in strategies/ (new ones included, by default window): run it on the full data and on the data cut at the
close of the last day; every file it writes (insights, trades, equity, log, objects; not run.json) must be identical, and the
same for a live run of the next day. A strategy, feature or training label that reads anything after "now" fails here.
Past: #324, #331, #319, #144, #124. The features themselves: tests/research/test_build.py; the portal: tests/core/test_portal.py."""
import filecmp
import json
from datetime import date
from pathlib import Path

import pytest
from test_timeline import _files, truncate

from quantlab.data import calendar as cal
from quantlab.engine import strategy_config
from quantlab.engine.api import STRATEGIES

DEFAULT = (date(2023, 2, 27), date(2023, 4, 10), None)      # LATE_FILER's late period has just become known
# Strategies that need another window or parameters on the fake data, each with why.
RUNS = {
    "global_etf": (*DEFAULT[:2], {"us_bonds": "RSP", "intl_stocks": "QQQ", "intl_bonds": "IWM"}),   # the fake data has no bond or foreign ETFs
    "stock_bonds_7030": (*DEFAULT[:2], {"bonds": "RSP"}),   # the fake data has no bond ETFs
    "buffett_strategy": (*DEFAULT[:2], {"cash_etf": "RSP"}),   # the fake data has no Treasury ETFs
    "short_7d": (date(2023, 2, 27), date(2023, 4, 10), {"grid": "M", "version": "t1"}),   # fake data: monthly features, model t1
    "live_test": (date(2024, 12, 2), date(2024, 12, 20), None),      # daily features: the fake data has them in Dec 2024
    "short_7d_wf": (date(2024, 12, 2), date(2024, 12, 20), None),    # trains on daily features: the fake data has them in Dec 2024
    "ensemble_21d": (date(2024, 12, 2), date(2024, 12, 30), None),   # trains on daily features with a 21-day label: the first answers come in mid-December
    "ensemble_21d_v2": (date(2024, 12, 2), date(2024, 12, 30), None),   # the same as ensemble_21d (a copy of it)
    "ensemble_21d_v3": (date(2024, 12, 2), date(2024, 12, 30), None),   # the same model as ensemble_21d (its ensemble.py is v2's)
}
NAMES = sorted(p.name for p in STRATEGIES.iterdir() if (p / "main.py").exists())
# Strategies that need a dev dependency, so they can never run online (production installs none: #332 item 64). Their tests are
# marked laptop; CI runs them after the rest, with the dev dependencies.
NEEDS_DEV = {"short_7d_wf": "trains with lightgbm", "ensemble_21d": "trains with lightgbm and scikit-learn",
             "ensemble_21d_v2": "trains with lightgbm and scikit-learn", "ensemble_21d_v3": "trains with lightgbm and scikit-learn"}
CASES = [pytest.param(n, marks=pytest.mark.laptop) if n in NEEDS_DEV else n for n in NAMES]


def _without_version(x):
    """A JSON value without "data_version" (the two stores are different versions by construction)."""
    if isinstance(x, dict):
        return {k: _without_version(v) for k, v in x.items() if k != "data_version"}
    return [_without_version(v) for v in x] if isinstance(x, list) else x


def _equal(a: Path, b: Path) -> bool:
    if filecmp.cmp(a, b, shallow=False):
        return True
    return a.suffix == ".json" and _without_version(json.loads(a.read_text())) == _without_version(json.loads(b.read_text()))


def _same(a: Path, b: Path) -> list[str]:
    """The files that differ between two run directories (run.json aside: ids, times, versions)."""
    files = [f for f in _files(a) if f != "run.json"]
    assert files == [f for f in _files(b) if f != "run.json"], f"the two runs wrote different files: {a} {b}"
    return [f for f in files if not _equal(a / f, b / f)]


def test_laptop_strategies_never_run_online():
    """A strategy that needs a dev dependency would fail online: neither outputs nor live_trade may be on."""
    for name in NEEDS_DEV:
        c = strategy_config.load(STRATEGIES / name)
        assert not (c.outputs.enabled or c.live_trade.enabled), (
            f"{name} {NEEDS_DEV[name]} (a dev dependency, not installed online): it can't run every day")


@pytest.mark.slow
@pytest.mark.parametrize("name", CASES)
def test_strategy_trades_or_emits_and_ignores_the_future(name, runner, store, tmp_path, request):
    start, cut, params = RUNS.get(name, DEFAULT)
    if (params or {}).get("version") == "t1":
        request.getfixturevalue("fake_models")                  # the fake model t1 (tests/engine/conftest.py)
    short = truncate(store, tmp_path / "short", cut)
    full_r, full = runner.run(STRATEGIES / name, start, cut, params=params, tag="full")
    assert full_r.status == "completed", (f"{name} fails on the fake data; give it a window or parameters in RUNS "
                                          f"(tests/engine/test_every_strategy.py): {full_r.error}")
    files = _files(full.run_dir)
    assert any(f.startswith("insights/") for f in files) or "trades.csv" in files, f"{name} neither traded nor emitted"
    cut_r, part = runner.run(STRATEGIES / name, start, cut, params=params, store=short, tag="cut")
    assert cut_r.status == "completed", cut_r.error
    assert _same(full.run_dir, part.run_dir) == [], f"{name}: data after {cut} changed these files"

    if name in NEEDS_DEV:
        return                                                   # trains: backtests only (self.train raises live)
    live = cal.next_session(cut)                                 # a live day runs after its close, with that day's data
    upto = truncate(store, tmp_path / "live", live)
    full_l, a = runner.run(STRATEGIES / name, live, live, params=params, live_mode=True, tag="full-live")
    cut_l, b = runner.run(STRATEGIES / name, live, live, params=params, live_mode=True, store=upto, tag="cut-live")
    assert full_l.status == cut_l.status == "completed", (full_l.error, cut_l.error)
    assert _same(a.run_dir, b.run_dir) == [], f"{name}: live on {live}, data after that day changed these files"
