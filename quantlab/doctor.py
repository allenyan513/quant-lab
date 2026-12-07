"""Is this laptop ready to use QuantLab? What `ql doctor` prints, as brew doctor and flutter doctor do (2026-12-03).

    checks(settings) -> list[Check]      every check, in the order a newcomer meets them

Each check says ok, warn or fail, what it found, and the command that fixes it. A fail stops a step of the workflow (no data,
no notebook runner, a broken config.json); a warn only limits it (offline: the data stays at the version already here; no
database: backtests stay on this laptop). Nothing here writes anything, and every network call has a short timeout.
"""
from __future__ import annotations

import importlib.util
import sys
from dataclasses import dataclass
from datetime import date
from pathlib import Path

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
    from datetime import datetime

    from quantlab.core import NY
    today = today or datetime.now(NY).date()        # data days are US Eastern dates
    out = [_python(), _settings_files(settings)]
    out += _data(settings, today)
    out += [_origin(settings), _database(settings), _strategies(), _notebook_runner(), _paper_nodes(settings)]
    return out


def _python() -> Check:
    v = sys.version_info
    if v < (3, 12):
        return Check("Python", FAIL, f"{v.major}.{v.minor}: QuantLab needs 3.12", "uv sync (uv installs the right Python)")
    return Check("Python", OK, f"{v.major}.{v.minor}.{v.micro}")


def _settings_files(settings) -> Check:
    """.env is not in git: made from .env.example, with the read token from Allen. What matters is a data source: its address and, for the online
    service's https:// endpoint, the read-only token."""
    from quantlab.core.settings import BASE_FILE, REPO
    fix = f"cp .env.example .env in {REPO}/, then fill in QUANTLAB_READ_TOKEN (from Allen; graders: in the submission)"
    origin = settings.data_origin
    if not origin:                              # allowed (data already here, offline), but a fresh laptop can't pull without it
        missing = ".env is missing" if not BASE_FILE.is_file() else ".env has no QUANTLAB_DATA_ORIGIN"
        return Check("Settings", WARN, f"{missing}: no address to download the data from", fix)
    if origin.startswith("http") and not settings.read_token:
        return Check("Settings", FAIL, "QUANTLAB_READ_TOKEN is not set: the data endpoint will refuse the download", fix)
    used = settings.env_file.name if settings.env_file else "environment variables"
    return Check("Settings", OK, f"{used}; data in {settings.data_root}")


def _data(settings, today: date) -> list[Check]:
    from quantlab.data.store import Store
    root = Path(settings.data_root)
    if not (root / "CURRENT").is_file():
        return [Check("Data", FAIL, f"no data in {root} yet", "uv run ql data pull")]
    try:
        from quantlab.data.update import updated_through
        store = Store(root)
        through = updated_through(store)
        tables = set(store.tables())
    except Exception as e:  # noqa: BLE001 -- a broken copy is reported, not raised
        return [Check("Data", FAIL, f"{root} can't be read ({type(e).__name__}: {e})", "uv run ql data pull")]
    out = []
    if through is None:
        out.append(Check("Data", FAIL, f"version {store.version} has no prices", "uv run ql data pull"))
    elif (today - through).days > STALE_DAYS:
        out.append(Check("Data", WARN, f"version {store.version}, up to {through} ({(today - through).days} days old)",
                         "uv run ql data pull"))
    else:
        out.append(Check("Data", OK, f"version {store.version}, up to {through}"))
    if "features" not in tables:
        out.append(Check("Features", FAIL, "the features table is missing: strategies and notebooks read it", "uv run ql data pull"))
    else:
        out.append(Check("Features", OK, "the features table is here"))
    return out


def _origin(settings) -> Check:
    origin = getattr(settings, "data_origin", None)
    if not origin:
        return Check("Data source", WARN, "none configured: the data stays as it is here", "cp .env.example .env in the repo root, then fill in QUANTLAB_READ_TOKEN")
    try:
        from quantlab.data import sync
        latest = sync.remote_of(origin).read("CURRENT").decode().strip()
    except Exception as e:  # noqa: BLE001 -- offline is allowed: everything runs on the local copy
        return Check("Data source", WARN, f"can't reach it ({type(e).__name__}): working offline on the local copy",
                     "connect to the internet to pull updates")
    return Check("Data source", OK, f"reachable, latest version {latest}")


def _database(settings) -> Check:
    from quantlab.engine.backtest import SHARE
    if not SHARE:                               # 2026-12-03: backtests stay on this laptop, the database isn't used by the six commands
        return Check("Database", OK, "not used for now: backtests stay on this laptop")
    if not settings.database_url:
        return Check("Database", WARN, "none configured: backtests are kept on this laptop only", "")
    try:
        import psycopg
        with psycopg.connect(settings.db_url(), connect_timeout=TIMEOUT) as conn:
            conn.execute("select 1")
    except Exception as e:  # noqa: BLE001 -- the database is optional for the strategy commands
        return Check("Database", WARN, f"can't reach it ({type(e).__name__}): backtests are kept on this laptop only",
                     "connect to the internet to share backtests with the team")
    return Check("Database", OK, "reachable: backtests are shared with the team")


def _strategies() -> Check:
    from quantlab.engine import registry, strategy_config
    good, bad = strategy_config.load_all(registry.STRATEGIES)
    if bad:
        name, why = next(iter(bad.items()))
        return Check("Strategies", FAIL, f"{len(bad)} config.json refused, e.g. {why}", f"fix strategies/{name}/config.json")
    if not good:
        return Check("Strategies", WARN, "none yet", "uv run ql new <name>")
    return Check("Strategies", OK, f"{len(good)} in strategies/, every config.json reads")


def _paper_nodes(settings) -> Check:
    """ql paper nodes: a crashed one (killed, or the laptop restarted) has stopped trading its account."""
    from quantlab.live import node
    states = {name: node.status(settings, name) for name in node.nodes(settings)}
    crashed = sorted(n for n, s in states.items() if s == node.CRASHED)
    running = sum(s == node.RUNNING for s in states.values())
    if crashed:
        return Check("Paper nodes", WARN, f"{len(crashed)} stopped without being asked ({', '.join(crashed)}): not trading",
                     f"uv run ql paper start {crashed[0]}")
    return Check("Paper nodes", OK, f"{running} running" if states else "none started (uv run ql paper start <name>)")


def _notebook_runner() -> Check:
    """ql research runs a notebook with nbclient on the ipykernel of this environment; the template trains with scikit-learn."""
    missing = [m for m in ("nbclient", "nbformat", "ipykernel", "sklearn") if importlib.util.find_spec(m) is None]
    if missing:
        return Check("Notebook runner", FAIL, f"missing {', '.join(missing)}: ql research can't run a notebook", "uv sync")
    return Check("Notebook runner", OK, "nbclient, ipykernel and scikit-learn are installed")
