"""A minimal service for local development: only mounts the internal API and the new UI, all data is fake.

    uv run python -m quantlab.api.internal.dev [--data ./data-dev] [--port 8000]
    cd web && pnpm dev                              # in another terminal: port 5173, /api proxied to 8000

- Data directory: if there is none under --data, make one with make_store (including a few backtest directories).
- Database: if QUANTLAB_DATABASE_URL is a local database, use it; if not set, start a temporary Postgres with initdb under pg/ in the data directory
  (stopped together with the service). **A non-local database is refused outright**: this makes fake run records in the database.
- Daily results: the live strategies' result files for the last two days of the fake data (quantlab/testing/seed.py, the real outputs.produce).
- Migrate to the latest, use seed_database to make 30 days of pipeline run records and experiment registrations; then make a few check results
  and security-mapping issues, registered strategies and a study.
- "Now" is set to noon of the last grading day of the fake data (the fake data is from 2024; with the real today, the overview would show nothing).
"""
import argparse
import hashlib
import shutil
import subprocess
import sys
from dataclasses import replace
from datetime import date, datetime
from datetime import time as dtime
from functools import partial
from pathlib import Path

from quantlab.core import NY, db
from quantlab.core.settings import REPO, load

from . import mount
from .providers import real_providers


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="python -m quantlab.api.internal.dev")
    ap.add_argument("--data", type=Path, default=REPO / "data-dev")
    ap.add_argument("--port", type=int, default=8000)
    ap.add_argument("--host", default="127.0.0.1")
    args = ap.parse_args(argv)

    import uvicorn
    from fastapi import FastAPI

    from quantlab.core.db import is_local
    from quantlab.data.store import Store
    from quantlab.testing.fixtures import make_store

    root = args.data.resolve()
    if not (root / "CURRENT").exists():
        print(f"Making a fake data directory: {root} (takes a minute or two the first time)")
        make_store(root)
    store = Store(root)
    settings = replace(load(), data_root=root, api_token=None)
    url, stop = settings.database_url, None
    if url and not is_local(url):
        print("QUANTLAB_DATABASE_URL is not a local database. Local development seeds fake data, so it must not connect to it.", file=sys.stderr)
        return 2
    if not url:
        url, stop = start_postgres(root / "pg")
    settings = replace(settings, database_url=url)
    db.migrate(url)
    connect = partial(db.connect, url)
    last_day = seed(settings, connect, store)
    seed_studies(settings, connect, store)

    p = real_providers(settings, connect)
    noon = datetime.combine(last_day, dtime(12, 0), NY)
    from quantlab.testing.seed import strategy_folders
    folders = strategy_folders(root.parent / "strategies-dev", FAKE_STRATEGIES)       # the repo's strategies plus two fake ones
    from quantlab.testing.seed import seed_paper
    seed_paper(settings, store, folders, connect)                                     # plus paper_demo, with a paper account
    p = replace(p, now=lambda: noon, strategies_root=folders)
    app = FastAPI(title="quantlab-dev", docs_url=None, redoc_url=None, openapi_url=None)
    mount(app, settings, connect, p)

    print(f"Fake data: {root}; database: {'temporary ' + str(root / 'pg') if stop else 'local'}; now = {noon:%Y-%m-%d %H:%M} (New York)")
    try:
        uvicorn.run(app, host=args.host, port=args.port)
    finally:
        if stop:
            stop()
    return 0


def start_postgres(data: Path):
    """Start a Postgres under data that listens only on a Unix socket (initdb first time). Returns (address, stop function)."""
    if not shutil.which("initdb"):
        raise SystemExit("No QUANTLAB_DATABASE_URL and no initdb: install Postgres, or configure a local database")
    sock = Path("/tmp") / f"ql-dev-{hashlib.sha1(str(data).encode()).hexdigest()[:8]}"   # socket paths have a length limit
    sock.mkdir(exist_ok=True)
    env = {"LC_ALL": "C", "PATH": "/usr/bin:/bin:/usr/local/bin:/opt/homebrew/bin"}
    if not (data / "PG_VERSION").exists():
        subprocess.run(["initdb", "-D", str(data), "-U", "postgres", "--auth=trust", "-E", "UTF8"], check=True,
                       stdout=subprocess.DEVNULL, env=env)
    subprocess.run(["pg_ctl", "-D", str(data), "-o", f"-k {sock} -c listen_addresses=''", "-w", "-l",
                    str(data / "log"), "start"], check=True, stdout=subprocess.DEVNULL, env=env)

    def stop():
        subprocess.run(["pg_ctl", "-D", str(data), "-m", "fast", "stop"], stdout=subprocess.DEVNULL, check=False, env=env)
    return f"postgresql://postgres@/postgres?host={sock}", stop


def seed(settings, connect, store) -> date:
    """Make the fake result files and database records (leave them alone if they exist). Returns the last grading day of the fake data."""
    from quantlab.data import quality
    from quantlab.testing.seed import grid_days, seed_database, seed_results
    seed_results(settings, store)
    last = grid_days(store, 1)[-1]
    with connect() as conn:
        seed_database(conn, store)
        if not conn.execute("select 1 from data_checks limit 1").fetchone():
            day = conn.execute("select max(as_of) as d from job_runs where product = 'data'").fetchone()["d"] or last
            checks = quality.run_checks(store, date.fromisoformat(store.info("calendar")["max_date"]))
            quality.record_checks(conn, day, checks, store.version)
            quality.record_issues(conn, [
                {"kind": "new_security", "sid": None, "detail": {"symbol": "NEWCO", "name": "Fake: a newly listed company",
                                                                   "exchange": "NASDAQ"}},
                {"kind": "symbol_change_inferred", "sid": 40, "detail": {"old": "OLDX", "new": "NEWX",
                                                                         "why": "Fake: same CIK, new symbol"}}])
        seed_team(conn)
    return last


FAKE_STRATEGIES = [
    {"name": "news_sentiment", "author": "Member A", "author_email": "a@example.com",
     "description": "Fake: the 30 stocks with the most positive after-hours news"},
    {"name": "rsi_volume", "author": "Member B", "description": "Fake: buy oversold names on rising volume"},
]


def seed_team(conn) -> None:
    """A few backtests of the fake strategies (fake_strategies): the console's left side and strategy page need something to show."""
    import numpy as np

    from quantlab.engine import registry
    from quantlab.research import experiments
    if conn.execute("select 1 from experiments where name = 'news_sentiment' limit 1").fetchone():
        return
    rng = np.random.default_rng(7)
    days = [d.isoformat() for d in __import__("pandas").bdate_range("2015-01-02", "2024-12-31").date][::5]
    bench = np.cumprod(1 + rng.normal(0.0025, 0.02, len(days)))
    for name, runs in (("news_sentiment", [("8.10%", "1.20%", "0.71", "-24.30%"), ("6.40%", "-0.50%", "0.55", "-28.90%")]),
                       ("rsi_volume", [("11.20%", "3.10%", "0.83", "-19.70%")])):
        for k, (annual, excess, sharpe, dd) in enumerate(runs):
            run_id = f"20250301T12000{k}-{name[:6]}"
            experiments.record_start(conn, {"run_id": run_id, "kind": "backtest", "name": name,
                                            "params": {"start": "2015-01-01", "end": None, "params": {"top": str(20 + 10 * k)}},
                                            "code_version": f"abc12{k}d", "where": "local", "status": "running",
                                            "started_at": f"2025-03-0{k + 1}T12:00:00Z"})
            experiments.record_finish(conn, run_id, "completed", {"statistics": {
                "Annual Return": annual, "Excess Annual Return": excess, "Sharpe Ratio": sharpe, "Max Drawdown": dd,
                "Annual Volatility": "18.00%", "Turnover (Annual)": "240.00%"}, "engine": registry.engine_fingerprint() if k == 0 else "2-5ca1ab1e0000"})
            mine = np.cumprod(1 + rng.normal(0.0018 + 0.0004 * k, 0.025, len(days)))
            registry.save_curve(conn, run_id, {"dates": days, "strategy": [round(float(v), 4) for v in mine],
                                               "benchmark": [round(float(v), 4) for v in bench]})


def seed_studies(settings, connect, store) -> None:
    """The research page needs something to show: when no studies are registered, run the ruler once on two features (same as ql admin study feature does)."""
    from quantlab.research import experiments
    from quantlab.research.grading import evaluate, to_evaluation
    from quantlab.research.panel import load_panel
    with connect() as conn:
        if conn.execute("select 1 from experiments where kind = 'study' limit 1").fetchone():
            return
    for name in ("roic", "earnings_yield"):
        params = {"feature": name, "horizon": 12, "grid": "M", "negate": False}
        with experiments.study("single_feature", params, store=store, settings=settings, connect=connect) as run:
            d = load_panel(store, horizons=(12,), grid="M", columns=[name])
            run.save_evaluation(to_evaluation(evaluate(d, d[name], horizon=12), "M"))


if __name__ == "__main__":
    raise SystemExit(main())
