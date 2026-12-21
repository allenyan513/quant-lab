"""Is this laptop ready to use QuantLab? What `ql doctor` prints, as brew doctor and flutter doctor do (2026-12-03).

    checks(settings) -> list[Check]      every check, in the order a newcomer meets them

Each check says ok, warn or fail, what it found, and the command that fixes it. A fail stops a step of the workflow (no data,
no notebook runner, a broken config.json); a warn only limits it (offline: the data stays at the version already here). Nothing here writes anything, and every network call has a short timeout.
"""
from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass
from datetime import date, datetime
from pathlib import Path

from quantlab.core import NY
from quantlab.core.errors import QuantLabError
from quantlab.core.settings import BASE_FILE, REPO
from quantlab.data import mirror, sync
from quantlab.data.store import Store
from quantlab.engine import registry, strategy_config
from quantlab.live import node, paper, trade

OK, WARN, FAIL = "ok", "warn", "fail"
STALE_DAYS = 7          # data older than this many calendar days gets a warn
TIMEOUT = 5             # seconds for each network check


@dataclass(frozen=True)
class Check:
    name: str
    level: str          # OK, WARN or FAIL
    detail: str
    fix: str = ""       # the command or step that fixes it; empty when ok


def checks(settings, today: date | None = None) -> list[Check]:

    today = today or datetime.now(NY).date()        # data days are US Eastern dates
    out = [_python(), _settings_files(settings)]
    out += _data(settings, today)
    out += [_origin(settings), _strategies(), _notebook_runner(), _paper_nodes(settings)]
    return out


def _python() -> Check:
    v = sys.version_info
    if v < (3, 12):
        return Check("Python", FAIL, f"{v.major}.{v.minor}: QuantLab needs 3.12", "uv sync (uv installs the right Python)")
    return Check("Python", OK, f"{v.major}.{v.minor}.{v.micro}")


def _settings_files(settings) -> Check:
    """.env is not in git: made from .env.example, with your own FMP key. Without the key the data can't be pulled or updated."""
    fix = f"cp .env.example .env in {REPO}/, then fill in QUANTLAB_FMP_API_KEY (your own key from financialmodelingprep.com)"
    if not settings.fmp_api_key:                # allowed (data already here, offline), but nothing can be pulled without it
        missing = ".env is missing" if not BASE_FILE.is_file() else ".env has no QUANTLAB_FMP_API_KEY"
        return Check("Settings", WARN, f"{missing}: no key to pull data from FMP", fix)
    used = settings.env_file.name if settings.env_file else "environment variables"
    return Check("Settings", OK, f"{used}; data in {settings.data_root}")


def _data(settings, today: date) -> list[Check]:
    root = Path(settings.data_root)
    fill = "uv run ql data pull" if mirror.enabled(settings) else "uv run ql data update"     # a copy of a master, or your own data
    if not (root / "CURRENT").is_file():
        return [Check("Data", FAIL, f"no data in {root} yet", fill if mirror.enabled(settings) else
                      f"{fill} (with your FMP key; to try QuantLab first: uv run ql admin data fake {root})")]
    try:
        from quantlab.data.update import updated_through  # lazy: loads pandas
        store = Store(root)
        through = updated_through(store)
        tables = set(store.tables())
    except Exception as e:  # noqa: BLE001 -- a broken copy is reported, not raised
        return [Check("Data", FAIL, f"{root} can't be read ({type(e).__name__}: {e})", fill)]
    out = []
    if through is None:
        out.append(Check("Data", FAIL, f"version {store.version} has no prices", fill))
    elif (today - through).days > STALE_DAYS:
        out.append(Check("Data", WARN, f"version {store.version}, up to {through} ({(today - through).days} days old)",
                         fill))
    else:
        out.append(Check("Data", OK, f"version {store.version}, up to {through}"))
    if "features" not in tables:
        out.append(Check("Features", FAIL, "the features table is missing: strategies and notebooks read it", fill))
    else:
        out.append(Check("Features", OK, "the features table is here"))
    return out


def _origin(settings) -> Check:
    """QUANTLAB_MODE: local (the data directory is the only copy) or cloud (a copy of the master, which should answer)."""
    if not mirror.enabled(settings):
        return Check("Data source", OK, "local mode: the data directory is the only copy")
    origin = settings.data_origin
    try:
        latest = sync.remote_of(origin).read("CURRENT").decode().strip()
    except QuantLabError as e:                  # a setting to change (the old https:// entry, the cloud extra missing)
        return Check("Data source", FAIL, str(e), e.fix or "fix QUANTLAB_DATA_ORIGIN in .env")
    except Exception as e:  # noqa: BLE001 -- offline is allowed: everything runs on the local copy
        return Check("Data source", WARN, f"can't reach it ({type(e).__name__}): working offline on the local copy",
                     "connect to the internet to pull updates")
    return Check("Data source", OK, f"cloud mode: a copy of {origin}, reachable, latest version {latest}")


def _strategies() -> Check:
    good, bad = strategy_config.load_all(registry.STRATEGIES)
    if bad:
        name, why = next(iter(bad.items()))
        return Check("Strategies", FAIL, f"{len(bad)} config.json refused, e.g. {why}", f"fix strategies/{name}/config.json")
    if not good:
        return Check("Strategies", WARN, "none yet", "uv run ql new <name>")
    return Check("Strategies", OK, f"{len(good)} in strategies/, every config.json reads")


def _paper_nodes(settings) -> Check:
    """ql paper and ql live nodes: a crashed one (killed, or the laptop restarted) or a failed one (its strategy raised)
    has stopped trading its account."""
    states = {(kind, name): node.status(settings, name, kind=kind) for kind in (paper.PREFIX, trade.KIND)
              for name in node.nodes(settings, kind)}
    crashed = sorted(k for k, s in states.items() if s == node.CRASHED)
    failed = sorted(k for k, s in states.items() if s == node.FAILED)
    running = sum(s == node.RUNNING for s in states.values())
    said = lambda keys: ", ".join(name if kind == paper.PREFIX else f"{name} (live)" for kind, name in keys)     # noqa: E731
    if failed:
        kind, name = failed[0]
        return Check("Trading nodes", WARN, f"{len(failed)} stopped because the strategy failed ({said(failed)}): not trading",
                     f"uv run ql {kind} logs {name}, fix it, then uv run ql {kind} start {name}")
    if crashed:
        kind, name = crashed[0]
        return Check("Trading nodes", WARN, f"{len(crashed)} stopped without being asked ({said(crashed)}): not trading",
                     f"uv run ql {kind} start {name}  (uv run ql autostart on: they come back by themselves)")
    return Check("Trading nodes", OK, f"{running} running" if states else "none started (uv run ql paper start <name>)")


def _notebook_runner() -> Check:
    """ql research runs a notebook with nbclient on the ipykernel of this environment; the ml template trains with scikit-learn."""
    missing = [m for m in ("nbclient", "nbformat", "ipykernel", "sklearn") if importlib.util.find_spec(m) is None]
    if missing:
        return Check("Notebook runner", FAIL, f"missing {', '.join(missing)}: ql research can't run a notebook", "uv sync")
    return Check("Notebook runner", OK, "nbclient, ipykernel and scikit-learn are installed")
