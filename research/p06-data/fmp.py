"""
fmp.py  (P6 - a careful client for the FMP API)
===============================================
Every FMP request in Phase 2 goes through `get()`, which does four jobs:

    1. RATE LIMIT   The Starter plan allows 300 requests a minute - SHARED
                    with a live business on the same key. We use at most 150,
                    and back off and retry on a 429 ("too many").
    2. BANDWIDTH    The plan also caps traffic at 20 GB per 30 days, again
                    shared. We ask for gzip (about 10x smaller), count BOTH
                    the compressed bytes received and their uncompressed size,
                    and STOP when the METER passes BUDGET_BYTES. Until a test
                    shows which one FMP bills, METER = "raw" (the larger).
    3. CACHE        Each answer is saved under data/fmp_cache/. Asking the
                    same question again reads the file - no request - so a
                    long download can stop and resume, and re-running an
                    analysis costs nothing.
    4. SECRECY      The API key is read from ../../.env and never printed:
                    error messages show the request WITHOUT it.

The key lives only in .env, which git ignores.
"""

from __future__ import annotations

import gzip
import hashlib
import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CACHE = ROOT / "data" / "fmp_cache"
BASE = "https://financialmodelingprep.com/stable/"

# The plan's 300/min is shared with a live business. The overnight download
# (business paused) ran at 250; with the business running we use 150.
REQUESTS_PER_MINUTE = 150
RETRIES = 5
# Our traffic budget for this project. The plan's 20 GB / 30 days is shared
# with the live business (~7 GB/month), so this project may use at most 10.
BUDGET_BYTES = 10 * 1024 ** 3
METER = "raw"   # "wire" = compressed bytes received, "raw" = uncompressed size
LEDGER = CACHE / "_bandwidth.json"   # running totals across runs


def read_env(name: str) -> str:
    """One value from ../../.env (KEY=value lines). Never printed."""
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit(f"{name} is missing from {ROOT / '.env'}")


class RateLimiter:
    """At most `per_minute` calls in any 60 seconds (thread-safe)."""

    def __init__(self, per_minute: int):
        self.gap = 60.0 / per_minute
        self.next_slot = 0.0
        self.lock = threading.Lock()

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            slot = max(now, self.next_slot)
            self.next_slot = slot + self.gap
        time.sleep(max(0.0, slot - now))


_limiter = RateLimiter(REQUESTS_PER_MINUTE)
_key: str | None = None
stats = {"requests": 0, "cache hits": 0, "errors": 0, "bytes wire": 0, "bytes raw": 0}
_ledger_lock = threading.Lock()


def bandwidth() -> dict[str, int]:
    """Bytes this project has pulled from FMP, all runs: wire and raw."""
    return json.loads(LEDGER.read_text()) if LEDGER.exists() else {"wire": 0, "raw": 0}


def _record(wire: int, raw: int) -> None:
    with _ledger_lock:
        total = bandwidth()
        total["wire"] += wire
        total["raw"] += raw
        LEDGER.parent.mkdir(parents=True, exist_ok=True)
        LEDGER.write_text(json.dumps(total))
        stats["bytes wire"] += wire
        stats["bytes raw"] += raw
    if total[METER] > BUDGET_BYTES:
        raise SystemExit(f"Bandwidth budget reached: {total[METER] / 1024 ** 3:.2f} GB "
                         f"({METER}) > {BUDGET_BYTES / 1024 ** 3:.0f} GB. Stopping.")


def progress() -> str:
    """One line for logs: requests this run, and the project's bandwidth so far."""
    total = bandwidth()
    return (f"requests {stats['requests']:,}, cache {stats['cache hits']:,}, "
            f"errors {stats['errors']:,} | project total: "
            f"{total['wire'] / 1024 ** 3:.2f} GB compressed, "
            f"{total['raw'] / 1024 ** 3:.2f} GB uncompressed "
            f"(budget {BUDGET_BYTES / 1024 ** 3:.0f} GB {METER})")


def cache_path(endpoint: str, params: dict) -> Path:
    """data/fmp_cache/<endpoint>/<readable name>.json - one file per question."""
    label = "_".join(f"{k}-{v}" for k, v in sorted(params.items()))
    safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in label)[:120]
    digest = hashlib.sha1(label.encode()).hexdigest()[:8]
    return CACHE / endpoint.replace("/", "__") / f"{safe or 'all'}_{digest}.json"


def get(endpoint: str, **params) -> list | dict | None:
    """The answer to one FMP question, from the cache or the API.

    Returns the parsed JSON, or None when FMP has no data / refuses (the
    refusal is cached too, so it is not asked again).
    """
    global _key
    path = cache_path(endpoint, params)
    if path.exists():
        stats["cache hits"] += 1
        saved = json.loads(path.read_text())
        return saved.get("data")

    if _key is None:
        _key = read_env("FMP_API_KEY")
    query = urllib.parse.urlencode({**params, "apikey": _key})
    shown = f"{endpoint}?{urllib.parse.urlencode(params)}"   # for messages: NO key

    for attempt in range(RETRIES):
        _limiter.wait()
        stats["requests"] += 1
        request = urllib.request.Request(f"{BASE}{endpoint}?{query}",
                                         headers={"Accept-Encoding": "gzip"})
        try:
            with urllib.request.urlopen(request, timeout=60) as r:
                wire = r.read()
                zipped = r.headers.get("Content-Encoding") == "gzip"
            body = gzip.decompress(wire) if zipped else wire
            _record(len(wire), len(body))
            data = json.loads(body)
            status = 200
            break
        except urllib.error.HTTPError as e:
            status = e.code
            if e.code == 429 or e.code >= 500:          # too fast / server trouble
                time.sleep(5 * 2 ** attempt)
                continue
            data = None                                  # 402/403/404: no access or no data
            break
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            status = -1
            time.sleep(5 * 2 ** attempt)
    else:
        stats["errors"] += 1
        raise RuntimeError(f"FMP request failed {RETRIES} times: {shown}")

    if status != 200:
        stats["errors"] += 1
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"request": shown, "status": status, "data": data}))
    return data
