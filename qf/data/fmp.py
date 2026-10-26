"""A careful FMP client for the monthly update (P6's rules, qf's own code).

    1. RATE      The plan's 300 requests / minute is SHARED with a live
                 business on the same key: qf uses at most RATE (120), backs
                 off and retries on 429 / 5xx.
    2. TRAFFIC   gzip; every response's size is added to the project's
                 bandwidth ledger (data/fmp_cache/_bandwidth.json, the same
                 file P6 used) and the run stops past BUDGET_BYTES.
    3. CACHE     Each answer is saved under data/qf_cache/fmp/ - asking the
                 same question again (a re-run, a resumed update) is free.
    4. SECRECY   The key is read from .env and never printed: messages show
                 the request without it.

Endpoints this plan does NOT include (checked 2026-10-26, HTTP 402):
eod-bulk, batch-quote - so prices and market caps come one company per call.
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
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from qf import paths

BASE = "https://financialmodelingprep.com/stable/"
RATE = 120                                   # requests a minute
RETRIES = 5
BUDGET_BYTES = 10 * 1024 ** 3                # the project's share of the plan's 20 GB / 30 days
LEDGER = paths.DATA / "fmp_cache" / "_bandwidth.json"
CACHE = paths.DATA / "qf_cache" / "fmp"


class Restricted(Exception):
    """The plan does not include this endpoint (HTTP 402)."""


def _key() -> str:
    for line in (paths.ROOT / ".env").read_text().splitlines():
        if line.startswith("FMP_API_KEY="):
            return line.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit(f"FMP_API_KEY is missing from {paths.ROOT / '.env'}")


class Client:
    def __init__(self, rate: int = RATE, cache: Path = CACHE, use_cache: bool = True) -> None:
        self.gap = 60.0 / rate
        self.cache = cache
        self.use_cache = use_cache
        self._next = 0.0
        self._lock = threading.Lock()
        self._ledger_lock = threading.Lock()
        self._k: str | None = None
        self.stats = {"requests": 0, "cache hits": 0, "errors": 0, "bytes": 0}

    # -- the one call ---------------------------------------------------------
    def get(self, endpoint: str, cache_tag: str = "", **params):
        """cache_tag: part of the cache file name, never sent - for questions
        without a date (the screener, a company's latest statements) whose
        answer changes over time: tag them with the update's date."""
        path = self._path(endpoint, {**params, **({"_tag": cache_tag} if cache_tag else {})})
        if self.use_cache and path.exists():
            self.stats["cache hits"] += 1
            saved = json.loads(gzip.decompress(path.read_bytes()))
            if saved["status"] == 402:
                raise Restricted(saved["request"])
            return saved["data"]
        if self._k is None:
            self._k = _key()
        shown = f"{endpoint}?{urllib.parse.urlencode(params)}"
        url = f"{BASE}{endpoint}?{urllib.parse.urlencode({**params, 'apikey': self._k})}"
        for attempt in range(RETRIES):
            self._wait()
            self.stats["requests"] += 1
            try:
                req = urllib.request.Request(url, headers={"Accept-Encoding": "gzip"})
                with urllib.request.urlopen(req, timeout=60) as r:
                    wire = r.read()
                    body = gzip.decompress(wire) if r.headers.get("Content-Encoding") == "gzip" else wire
                self._record(len(wire), len(body))
                data, status = json.loads(body), 200
                break
            except urllib.error.HTTPError as e:
                if e.code == 429 or e.code >= 500:
                    time.sleep(5 * 2 ** attempt)
                    continue
                data, status = None, e.code
                break
            except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
                time.sleep(5 * 2 ** attempt)
        else:
            self.stats["errors"] += 1
            raise RuntimeError(f"FMP request failed {RETRIES} times: {shown}")
        if status != 200:
            self.stats["errors"] += 1
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(json.dumps({"request": shown, "status": status, "data": data}).encode()))
        if status == 402:
            raise Restricted(shown)
        return data

    def get_many(self, endpoint: str, params: list[dict], workers: int = 8, cache_tag: str = "") -> list:
        """The same endpoint for many companies, in parallel (still rate-limited)."""
        with ThreadPoolExecutor(workers) as pool:
            return list(pool.map(lambda p: self.get(endpoint, cache_tag=cache_tag, **p), params))

    # -- helpers --------------------------------------------------------------
    def _wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            slot = max(now, self._next)
            self._next = slot + self.gap
        time.sleep(max(0.0, slot - now))

    def _path(self, endpoint: str, params: dict) -> Path:
        label = "_".join(f"{k}-{v}" for k, v in sorted(params.items()))
        safe = "".join(c if c.isalnum() or c in "-_." else "_" for c in label)[:100]
        digest = hashlib.sha1(label.encode()).hexdigest()[:8]
        return self.cache / endpoint.replace("/", "__") / f"{safe or 'all'}_{digest}.json.gz"

    def _record(self, wire: int, raw: int) -> None:
        with self._ledger_lock:
            total = json.loads(LEDGER.read_text()) if LEDGER.exists() else {"wire": 0, "raw": 0}
            total["wire"] += wire
            total["raw"] += raw
            LEDGER.parent.mkdir(parents=True, exist_ok=True)
            LEDGER.write_text(json.dumps(total))
            self.stats["bytes"] += raw
        if total["raw"] > BUDGET_BYTES:
            raise SystemExit(f"bandwidth budget reached: {total['raw'] / 1024 ** 3:.2f} GB > "
                             f"{BUDGET_BYTES / 1024 ** 3:.0f} GB")

    def summary(self) -> str:
        s = self.stats
        return (f"{s['requests']:,} requests, {s['cache hits']:,} from cache, {s['errors']:,} errors, "
                f"{s['bytes'] / 1e6:.1f} MB")
