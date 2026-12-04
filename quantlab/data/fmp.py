"""FMP client: rate limiting, retries, traffic accounting, archiving of raw responses.

It only handles "how to call", not "what to call or how to interpret it": which endpoint each dataset uses and how the
returned fields become tables is in quantlab/data/ingest/.

About the plan: bulk endpoints (eod-bulk etc.) cannot be used; calling them gives 402 -> Restricted.
Only the "current quote" endpoints like batch-quote can fetch several securities at once, up to about 1,000 codes per
call (more makes the URL too long).
History endpoints return at most 5,000 rows per call, and without from/to they give only the last few years, so a
history call must always carry a date range.
"""
import json
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from pathlib import Path
from typing import Literal

import httpx

from quantlab.core.errors import QuantLabError

BASE = "https://financialmodelingprep.com/stable/"
RETRIES = 5
# BATCH_SYMBOLS = 800          # how many codes per batch-quote: 1,000 works, leave some margin
BATCH_SYMBOLS = 800
MAX_ROWS = 5000              # MAX_ROWS = 5000              # most rows a history endpoint returns in one call


class FmpError(QuantLabError):
    """FMP returned an error, or it still failed after retries."""

    def __init__(self, endpoint: str, message: str):
        self.endpoint = endpoint
        super().__init__(f"FMP {endpoint}: {message}")


class Restricted(FmpError):
    """The plan does not include this endpoint (HTTP 402)."""

    def __init__(self, endpoint: str):
        super().__init__(endpoint, "endpoint not included in the plan (402)")


class BudgetExceeded(FmpError):
    """The rolling 30-day traffic went over the set limit."""


BUDGET_BYTES = 10 * 1024 ** 3   # the pipeline's limit on the rolling 30-day traffic (10 GB)


class FmpClient:
    @classmethod
    def for_store(cls, settings, store) -> "FmpClient":
        """The client the data jobs use: key and rate from settings, the 30-day budget, the traffic ledger in the store."""
        return cls(settings.fmp_api_key, settings.fmp_rate, BUDGET_BYTES, usage_path=store.root / "raw" / "fmp" / "_usage.json")

    def __init__(self, api_key: str, rate: int = 120, budget_bytes: int | None = None, usage_path: Path | None = None,
                 recorder: Callable[[str, dict, object], None] | None = None,
                 transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, today: Callable[[], date] = date.today):
        """rate: most calls per minute. budget_bytes: limit of the rolling 30-day traffic, over it raises
        BudgetExceeded; None = no limit.
        usage_path: the traffic ledger file (bytes used per day), accumulated across processes; None = only count this
        run in memory.
        recorder: called once per successful response with (endpoint, params, content), used to archive raw responses.
        transport, sleep, clock, today: replaced with fakes in tests."""
        if not api_key:
            raise FmpError("-", "no FMP API key (environment variable FMP_API_KEY)")
        self._key = api_key
        self._http = httpx.Client(base_url=BASE, timeout=90, transport=transport)
        self._gap = 60.0 / max(rate, 1)
        self._sleep, self._clock, self._today = sleep, clock, today
        self._lock = threading.Lock()
        # self._next = 0.0                      # the earliest time the next call may be sent
        self._next = 0.0
        self._budget, self._usage_path = budget_bytes, usage_path
        self._usage = self._load_usage()
        self._recorder = recorder
        # self.calls, self.bytes = 0, 0         # number of calls sent and bytes received by this object
        self.calls, self.bytes = 0, 0

    def get(self, endpoint: str, **params) -> list | dict:
        """Call one endpoint and return the parsed JSON. 429 and 5xx back off and retry automatically; 402 raises
        Restricted."""
        self._check_budget(endpoint)
        last = "no response"
        for attempt in range(RETRIES):
            self._wait()
            try:
                r = self._http.get(endpoint, params={**params, "apikey": self._key})
            except httpx.HTTPError as e:
                last = f"network error {type(e).__name__}"
                self._sleep(min(60, 2 ** attempt * 2))
                continue
            with self._lock:
                self.calls += 1
            if r.status_code == 402:
                raise Restricted(endpoint)
            if r.status_code == 429 or r.status_code >= 500:
                last = f"HTTP {r.status_code}"
                # self._sleep(min(60, 2 ** attempt * 2))        # 2, 4, 8, 16, 32 seconds
                self._sleep(min(60, 2 ** attempt * 2))
                continue
            if r.status_code != 200:
                raise FmpError(endpoint, f"HTTP {r.status_code}: {r.text[:200]}")
            self._account(len(r.content))
            try:
                data = r.json()
            except ValueError as e:
                raise FmpError(endpoint, f"response is not JSON: {r.text[:120]}") from e
            if isinstance(data, dict) and "Error Message" in data:
                raise FmpError(endpoint, str(data["Error Message"])[:200])
            if self._recorder is not None:
                self._recorder(endpoint, params, data)
            return data
        raise FmpError(endpoint, f"still failing after {RETRIES} retries ({last})")

    def get_many(self, endpoint: str, params_list: Sequence[dict], workers: int = 8,
                 on_error: Literal["raise", "skip"] = "skip") -> list[tuple[dict, list | dict | None]]:
        """Call the same endpoint concurrently, returning [(params, result)] in the same order as params_list.
        skip: a single failure returns None and does not affect the others (one security failing to fetch in the daily
        update should not fail the whole update).
        Restricted and BudgetExceeded do not count as a "single failure" and are raised anyway: they hold for every
        call."""
        def one(params):
            try:
                return params, self.get(endpoint, **params)
            except (Restricted, BudgetExceeded):
                raise
            except FmpError:
                if on_error == "raise":
                    raise
                return params, None

        if not params_list:
            return []
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(params_list)))) as pool:
            return list(pool.map(one, params_list))

    def set_recorder(self, recorder: Callable[[str, dict, object], None] | None) -> None:
        """Switch where archives go. Each transaction uses its own; when a transaction is abandoned, what it collected
        is dropped with it."""
        self._recorder = recorder

    def close(self) -> None:
        self._save_usage()
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- Rate limiting --

    def _wait(self) -> None:
        """Spread the calls evenly: at least 60/rate seconds between two adjacent ones. Shared by several threads."""
        with self._lock:
            now = self._clock()
            at = max(now, self._next)
            self._next = at + self._gap
        if at > now:
            self._sleep(at - now)

    # -- Traffic accounting --

    def usage_30d(self) -> int:
        """Bytes used in the last 30 days (including this run)."""
        cut = (self._today() - timedelta(days=30)).isoformat()
        return sum(n for day, n in self._usage.items() if day > cut)

    def _check_budget(self, endpoint: str) -> None:
        if self._budget is not None and self.usage_30d() >= self._budget:
            raise BudgetExceeded(endpoint, f"30-day traffic is {self.usage_30d() / 1e9:.2f} GB, "
                                           f"over the {self._budget / 1e9:.2f} GB limit")

    def _account(self, n: int) -> None:
        with self._lock:
            self.bytes += n
            day = self._today().isoformat()
            self._usage[day] = self._usage.get(day, 0) + n
            flush = self.calls % 200 == 0
        if flush:
            self._save_usage()

    def _load_usage(self) -> dict[str, int]:
        if self._usage_path is None or not self._usage_path.exists():
            return {}
        try:
            return {str(k): int(v) for k, v in json.loads(self._usage_path.read_text()).items()}
        except (ValueError, OSError):
            # return {}                         # the ledger is broken: start counting from zero, do not let it block
            # the update
            return {}

    def _save_usage(self) -> None:
        if self._usage_path is None:
            return
        cut = (self._today() - timedelta(days=60)).isoformat()
        with self._lock:
            keep = {day: n for day, n in self._usage.items() if day > cut}
        self._usage_path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self._usage_path.with_name(self._usage_path.name + ".tmp")
        tmp.write_text(json.dumps(keep, sort_keys=True))
        tmp.replace(self._usage_path)


def chunks(items: Sequence, size: int) -> list[list]:
    return [list(items[i:i + size]) for i in range(0, len(items), size)]


def date_windows(first: date, last: date, sessions_per_call: int = MAX_ROWS) -> list[tuple[date, date]]:
    """Split a date range into segments, each with no more trading days than one call can return rows. A conservative
    estimate of 252 trading days per year."""
    span = timedelta(days=int(sessions_per_call / 252 * 365) - 30)
    out, lo = [], first
    while lo <= last:
        hi = min(last, lo + span)
        out.append((lo, hi))
        lo = hi + timedelta(days=1)
    return out
