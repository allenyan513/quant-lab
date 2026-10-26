"""
edgar.py  (P12 - a careful client for SEC EDGAR, free)
=======================================================
Every EDGAR request in P12 goes through `get()`, which does three jobs, as
P6's fmp.py does for FMP:
    1. RATE LIMIT   The SEC allows 10 requests a second per user; we use 8,
                    and back off and retry on a 429 or a server error.
    2. IDENTITY     The SEC asks every script to say who it is: a User-Agent
                    with a name and a contact email. It is read from ../../.env
                    (SEC_USER_AGENT=...), which git ignores.
    3. CACHE        Each answer is saved gzipped under data/edgar_cache/, at
                    the same path as on sec.gov. Asking again reads the file,
                    so a long download can stop and resume. A 404 is cached
                    too (as an empty marker), so it is not asked again.
No traffic budget is needed: EDGAR is free and does not share FMP's quota.
"""

from __future__ import annotations

import gzip
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
CACHE = ROOT / "data" / "edgar_cache"
REQUESTS_PER_SECOND = 8
RETRIES = 5
MISSING = b"\x00missing"          # the cached marker for a 404


def read_env(name: str) -> str:
    """One value from ../../.env (KEY=value lines)."""
    for line in (ROOT / ".env").read_text().splitlines():
        if line.startswith(f"{name}="):
            return line.split("=", 1)[1].strip().strip("\"'")
    raise SystemExit(f"{name} is missing from {ROOT / '.env'} - add a line like\n"
                     f'  {name}="Your Name your@email.com"\n(the SEC asks scripts to identify themselves)')


class RateLimiter:
    """At most `per_second` calls in any second (thread-safe)."""

    def __init__(self, per_second: int):
        self.gap = 1.0 / per_second
        self.next_slot = 0.0
        self.lock = threading.Lock()

    def wait(self) -> None:
        with self.lock:
            now = time.monotonic()
            slot = max(now, self.next_slot)
            self.next_slot = slot + self.gap
        time.sleep(max(0.0, slot - now))


_limiter = RateLimiter(REQUESTS_PER_SECOND)
_agent: str | None = None
stats = {"requests": 0, "cache hits": 0, "missing": 0, "errors": 0, "bytes": 0}


def cache_path(url: str) -> Path:
    """data/edgar_cache/<host>/<path>.gz - the URL's own layout."""
    u = urllib.parse.urlparse(url)
    return CACHE / u.netloc / (u.path.lstrip("/") + ".gz")


def get(url: str, keep: bool = True) -> bytes | None:
    """The body at `url`, from the cache or EDGAR; None if it does not exist.
    keep=False skips the cache (big documents whose text is saved elsewhere)."""
    global _agent
    path = cache_path(url)
    if keep and path.exists():
        stats["cache hits"] += 1
        body = gzip.decompress(path.read_bytes())
        return None if body == MISSING else body

    if _agent is None:
        _agent = read_env("SEC_USER_AGENT")
    request = urllib.request.Request(url, headers={"User-Agent": _agent, "Accept-Encoding": "gzip"})
    for attempt in range(RETRIES):
        _limiter.wait()
        stats["requests"] += 1
        try:
            with urllib.request.urlopen(request, timeout=60) as r:
                wire = r.read()
                body = gzip.decompress(wire) if r.headers.get("Content-Encoding") == "gzip" else wire
            stats["bytes"] += len(wire)
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                body = MISSING
                stats["missing"] += 1
                break
            if e.code in (403, 429) or e.code >= 500:     # too fast / server trouble
                time.sleep(5 * 2 ** attempt)
                continue
            raise
        except (urllib.error.URLError, TimeoutError):
            time.sleep(5 * 2 ** attempt)
    else:
        stats["errors"] += 1
        raise RuntimeError(f"EDGAR request failed {RETRIES} times: {url}")

    if keep:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(gzip.compress(body))
    return None if body == MISSING else body


def progress() -> str:
    return (f"requests {stats['requests']:,}, cache {stats['cache hits']:,}, missing {stats['missing']:,}, "
            f"errors {stats['errors']:,}, {stats['bytes'] / 1024 ** 2:,.0f} MB received")
