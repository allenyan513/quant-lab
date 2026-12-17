"""FMP client: rate limiting, retries, traffic accounting, archiving of raw responses.

It only handles "how to call", not "what to call or how to interpret it": which endpoint each dataset uses is in
provider.py, and how the returned fields become tables in parse.py.

About the plan: bulk endpoints (eod-bulk etc.) cannot be used; calling them gives 402 -> Restricted.
Only the "current quote" endpoints like batch-quote can fetch several securities at once, up to about 1,000 codes per
call (more makes the URL too long).
History endpoints return at most 5,000 rows per call, and without from/to they give only the last few years, so a
history call must always carry a date range.
"""
import threading
import time
from collections.abc import Callable, Sequence
from concurrent.futures import ThreadPoolExecutor
from datetime import date, timedelta
from typing import Literal

import httpx

from quantlab.data.providers.base import SourceError

BASE = "https://financialmodelingprep.com/stable/"
RETRIES = 5
# BATCH_SYMBOLS = 800          # how many codes per batch-quote: 1,000 works, leave some margin
BATCH_SYMBOLS = 800
MAX_ROWS = 5000              # MAX_ROWS = 5000              # most rows a history endpoint returns in one call
MIN_RATE = 30                # slowing down on 429 stops here (calls per minute)
PROGRESS_EVERY = 30.0        # get_many reports how far it is at most once per this many seconds (when progress is set)
SLOW_EVERY = 30.0            # at most one slowdown per this many seconds: one burst of 429s from 8 threads halves once


class FmpError(SourceError):
    """FMP returned an error, or it still failed after retries."""

    def __init__(self, endpoint: str, message: str):
        self.endpoint = endpoint
        super().__init__(f"FMP {endpoint}: {message}")


class Restricted(FmpError):
    """The plan does not include this endpoint (HTTP 402)."""

    def __init__(self, endpoint: str):
        super().__init__(endpoint, "endpoint not included in the plan (402)")


class BudgetExceeded(FmpError):
    """This client (one run) has received more than its traffic limit."""


class FmpClient:
    def __init__(self, api_key: str, rate: int = 120, budget_bytes: int | None = None,
                 recorder: Callable[[str, dict, object], None] | None = None,
                 transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic):
        """rate: most calls per minute. budget_bytes: the most bytes this client may receive, a safety limit for one
        run (a runaway loop), not FMP's 30-day quota: once reached, the next call raises BudgetExceeded; None = no limit.
        Per process on purpose (#369, Allen 2026-12-06): a Cloud Run instance starts with an empty disk, so a ledger
        file never added up across runs; nothing is kept between runs.
        recorder: called once per successful response with (endpoint, params, content), used to archive raw responses.
        transport, sleep, clock: replaced with fakes in tests."""
        if not api_key:
            raise FmpError("-", "no FMP API key (environment variable QUANTLAB_FMP_API_KEY)")
        self._key = api_key
        self._http = httpx.Client(base_url=BASE, timeout=90, transport=transport)
        self._gap = 60.0 / max(rate, 1)
        self._slowed_at = None                  # clock time of the last slowdown
        self._sleep, self._clock = sleep, clock
        self._lock = threading.Lock()
        # self._next = 0.0                      # the earliest time the next call may be sent
        self._next = 0.0
        self._budget = budget_bytes
        self._recorder = recorder
        self._progress: Callable[[str], None] | None = None
        self._answers = None                    # quantlab/data/providers/answers.Answers, set by the daily update
        # self.calls, self.bytes = 0, 0         # number of calls sent and bytes received by this object
        self.calls, self.bytes = 0, 0

    def get(self, endpoint: str, **params) -> list | dict:
        """Call one endpoint and return the parsed JSON. 429 and 5xx back off and retry automatically; 402 raises
        Restricted. With answers set (a rerun of the same day's update), an answer kept from before is returned without a
        call."""
        if self._answers is not None and (kept := self._answers.get(endpoint, params)) is not None:
            if self._recorder is not None:
                self._recorder(endpoint, params, kept)
            return kept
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
            if r.status_code == 429:
                self._slow_down()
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
            if self._answers is not None:
                self._answers.put(endpoint, params, data)
            return data
        raise FmpError(endpoint, f"still failing after {RETRIES} retries ({last})")

    def get_many(self, endpoint: str, params_list: Sequence[dict], workers: int = 8,
                 on_error: Literal["raise", "skip"] = "skip") -> list[tuple[dict, list | dict | None]]:
        """Call the same endpoint concurrently, returning [(params, result)] in the same order as params_list.
        skip: a single failure returns None and does not affect the others (one security failing to fetch in the daily
        update should not fail the whole update).
        Restricted and BudgetExceeded do not count as a "single failure" and are raised anyway: they hold for every
        call."""
        total, started = len(params_list), self._clock()
        state = {"done": 0, "said": started}

        def one(params):
            try:
                return params, self.get(endpoint, **params)
            except (Restricted, BudgetExceeded):
                raise
            except FmpError:
                if on_error == "raise":
                    raise
                return params, None
            finally:
                self._report(endpoint, total, started, state)

        if not params_list:
            return []
        with ThreadPoolExecutor(max_workers=max(1, min(workers, len(params_list)))) as pool:
            return list(pool.map(one, params_list))

    def _report(self, endpoint: str, total: int, started: float, state: dict) -> None:
        """One call of a get_many finished: every PROGRESS_EVERY seconds, say how many are done and about how long the
        rest takes (a whole-market fetch is thousands of calls, ten minutes or more, and printed nothing before)."""
        with self._lock:
            state["done"] += 1
            now, done = self._clock(), state["done"]
            if self._progress is None or done == total or now - state["said"] < PROGRESS_EVERY:
                return
            state["said"] = now
        left = (now - started) / done * (total - done)
        self._progress(f"  {endpoint}: {done:,} of {total:,} calls, about {max(1, round(left / 60))} min left")

    def set_progress(self, progress: Callable[[str], None] | None) -> None:
        """Where get_many reports how far it is (the update's log); None = say nothing."""
        self._progress = progress

    def set_answers(self, answers) -> None:
        """Keep every answer in answers (quantlab/data/providers/answers.py) and answer from it first; None = off."""
        self._answers = answers

    def set_recorder(self, recorder: Callable[[str, dict, object], None] | None) -> None:
        """Switch where archives go. Each transaction uses its own; when a transaction is abandoned, what it collected
        is dropped with it."""
        self._recorder = recorder

    def close(self) -> None:
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # -- Rate limiting --

    @property
    def rate(self) -> int:
        """Calls per minute now: the rate asked for, halved after each 429 (FMP's plans allow different rates)."""
        return round(60.0 / self._gap)

    def _slow_down(self) -> None:
        """FMP said 429 (too many calls for this plan): halve the rate for the rest of this client's life, at most once
        per SLOW_EVERY seconds and not below MIN_RATE."""
        with self._lock:
            now = self._clock()
            if self._slowed_at is not None and now - self._slowed_at < SLOW_EVERY:
                return
            self._slowed_at = now
            self._gap = min(self._gap * 2, 60.0 / MIN_RATE)

    def _wait(self) -> None:
        """Spread the calls evenly: at least 60/rate seconds between two adjacent ones. Shared by several threads."""
        with self._lock:
            now = self._clock()
            at = max(now, self._next)
            self._next = at + self._gap
        if at > now:
            self._sleep(at - now)

    # -- Traffic accounting --

    def _check_budget(self, endpoint: str) -> None:
        if self._budget is not None and self.bytes >= self._budget:
            raise BudgetExceeded(endpoint, f"this run has received {self.bytes / 1e9:.2f} GB, "
                                           f"over its {self._budget / 1e9:.2f} GB limit")

    def _account(self, n: int) -> None:
        with self._lock:
            self.bytes += n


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
