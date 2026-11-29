"""Cloud backtests: the "Run backtest" button on a strategy's page.

    API  POST /api/team/strategies/{name}/backtests   checks, queues a row in experiments (status queued, place cloud), then start()
    runner service  POST /run {run_id}                 execute(): claim the row, run_and_record (quantlab/engine/backtest.py), finish it

The runner is the same image as the API, deployed as its own Cloud Run service (runner-quant-lab, `uvicorn quantlab.runner.app:app`) with a
read-only identity: the member database account (qclab_member) and a bucket account that can only write under runs/. It runs only the code in the
image, i.e. strategies merged into main. Cloud Run gives CPU only while a request is in flight, so the backtest runs inside the /run request
(up to the service's 60-minute timeout); start() waits a few seconds and returns, like the daily pipeline's start (quantlab/jobs/start.py).
Without QCLAB_RUNNER_URL (a laptop) the API calls execute() itself in a thread instead.
"""
from __future__ import annotations

from datetime import date

import httpx

UNDER_WAY_SECONDS = 10.0       # wait this long for the runner: an error comes back in time, a real run doesn't


def start(url: str, token: str | None, run_id: str) -> dict:
    """POST <url>/run without waiting for the backtest. {"started": True} when it is under way; otherwise {"started": False, "error": ...}."""
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    try:
        r = httpx.post(f"{url.rstrip('/')}/run", json={"run_id": run_id}, headers=headers,
                       timeout=httpx.Timeout(UNDER_WAY_SECONDS, connect=10.0))
    except httpx.ReadTimeout:
        return {"started": True}
    except httpx.HTTPError as e:
        return {"started": False, "error": f"Runner unavailable: {type(e).__name__}: {e}"}
    if r.status_code == 200:
        return {"started": True, "body": r.json()}              # a run that finished within the wait
    return {"started": False, "error": f"Runner unavailable: HTTP {r.status_code} {r.text[:300]}"}


def execute(settings, run_id: str, open_store=None) -> dict:
    """Run one queued cloud backtest to the end. Returns {"run_id", "status"}; "skipped" when the row was not queued (already taken).
    open_store: () -> Store or None; default: the data directory, refreshed from the bucket."""
    from quantlab.core import db
    from quantlab.research import experiments as E

    with db.connect(settings.db_url()) as conn:
        row = E.claim(conn, run_id)
    if row is None:
        return {"run_id": run_id, "status": "skipped"}
    try:
        store = (open_store or _open_store)(settings)
        if store is None:
            raise RuntimeError("the runner's data directory is not ready (no CURRENT)")
        asked = row["params"] or {}
        from quantlab.engine.backtest import run_and_record
        _, code = run_and_record(settings, row["name"], store=store, start=_day(asked.get("start")), end=_day(asked.get("end")),
                                 params=asked.get("params") or {}, run_id=run_id, where="cloud", requested_by=row["requested_by"])
        return {"run_id": run_id, "status": "failed" if code else "completed"}
    except Exception as e:  # noqa: BLE001 -- anything before or around the run (no data, unknown strategy, NotSupported): the row says failed
        with db.connect(settings.db_url()) as conn:
            E.record_finish(conn, run_id, "failed", None, repr(e))
        return {"run_id": run_id, "status": "failed"}


def _open_store(settings):
    from quantlab.data import mirror
    from quantlab.data.store import Store
    mirror.ensure_fresh(settings)
    return Store(settings.data_root) if (settings.data_root / "CURRENT").exists() else None


def _day(text: str | None) -> date | None:
    return date.fromisoformat(text) if text else None
