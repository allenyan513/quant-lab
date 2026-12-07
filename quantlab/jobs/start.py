"""Start the daily pipeline without waiting for it (2026-11-27: Cloud Scheduler calls the service instead of GitHub Actions).

Cloud Scheduler waits at most 30 minutes for a request, and the pipeline takes about 40 (the data step alone 27-38 minutes). So the scheduler
calls POST /tasks/daily/start, which sends POST /tasks/daily to this same service, waits only until that request is under way, and returns 202.
The pipeline then runs inside that second request like before: Cloud Run gives it CPU while it is in flight, up to the service's 3600 s timeout.
Over HTTP/1.1 Cloud Run does not pass a client's disconnect on to the container, so the run keeps going after the starter has gone
(https://cloud.google.com/run/docs/troubleshooting). Two runs at once are harmless: the second finds the pipeline lock taken and stops with "busy".

`ql admin job start daily [--as-of D]` does the same from a laptop (Allen, with ~/.config/quantlab/prod.env): reruns and backfills.
"""
from datetime import date

import httpx

UNDER_WAY_SECONDS = 10.0       # wait this long for an answer: an error or a quick "nothing to do" comes back in time, a real run doesn't


def start(url: str, authorization: str | None, as_of: date | None = None, call=None) -> dict:
    """POST <url>/tasks/daily (?as_of=, ?call= the task_calls record of the call that started it) and return without waiting for the pipeline.
    {"started": True} when the request is under way and no answer came within UNDER_WAY_SECONDS;
    {"started": False, "status": code, "body": ...} when the service answered within that time (a quick "done" / "busy", or an error)."""
    params = {"as_of": as_of.isoformat()} if as_of else {}
    if call is not None:
        params["call"] = str(call)
    headers = {"Authorization": authorization} if authorization else {}
    try:
        r = httpx.post(f"{url.rstrip('/')}/tasks/daily", params=params or None, headers=headers,
                       timeout=httpx.Timeout(UNDER_WAY_SECONDS, connect=10.0))
    except httpx.ReadTimeout:
        return {"started": True}
    try:
        body = r.json()
    except ValueError:
        body = r.text[:500]
    return {"started": False, "status": r.status_code, "body": body}
