"""FMP client: rate limiting, retries, traffic accounting, archiving. Uses a fake transport layer and never touches the real FMP."""
from datetime import date

import httpx
import pytest

from quantlab.data.providers.base import chunks
from quantlab.data.providers.fmp.client import BudgetExceeded, FmpClient, FmpError, Restricted, date_windows


class Clock:
    """A fake clock: sleep moves time forward."""

    def __init__(self):
        self.t, self.slept = 0.0, []

    def now(self):
        return self.t

    def sleep(self, seconds):
        self.slept.append(seconds)
        self.t += seconds


def client(handler, clock=None, **kw):
    clock = clock or Clock()
    c = FmpClient("test-key", transport=httpx.MockTransport(handler), sleep=clock.sleep, clock=clock.now, **kw)
    return c, clock


def ok(request):
    return httpx.Response(200, json=[{"symbol": request.url.params.get("symbol"), "n": 1}])


def test_get_returns_json_and_sends_the_key():
    seen = []

    def handler(request):
        seen.append(request)
        return ok(request)

    c, _ = client(handler)
    assert c.get("profile", symbol="AAPL") == [{"symbol": "AAPL", "n": 1}]
    assert seen[0].url.path == "/stable/profile" and seen[0].url.params["apikey"] == "test-key"
    assert c.calls == 1 and c.bytes > 0


def test_needs_a_key():
    with pytest.raises(FmpError, match="API key"):
        FmpClient("")


def test_restricted_and_errors():
    c, _ = client(lambda r: httpx.Response(402, text="Restricted Endpoint"))
    with pytest.raises(Restricted, match="402"):
        c.get("eod-bulk", date="2026-11-17")
    c, _ = client(lambda r: httpx.Response(200, json={"Error Message": "Invalid API KEY."}))
    with pytest.raises(FmpError, match="Invalid API KEY"):
        c.get("profile", symbol="AAPL")
    c, _ = client(lambda r: httpx.Response(404, text="not found"))
    with pytest.raises(FmpError, match="HTTP 404"):
        c.get("nope")
    c, _ = client(lambda r: httpx.Response(200, text="<html>not JSON</html>"))
    with pytest.raises(FmpError, match="not JSON"):
        c.get("profile")


def test_retries_429_and_5xx_with_backoff():
    answers = iter([429, 503, 200])
    c, clock = client(lambda r: httpx.Response(next(answers), json=[]))
    assert c.get("profile", symbol="AAPL") == []
    assert [s for s in clock.slept if s >= 2] == [2, 4]            # back off 2 seconds, 4 seconds
    c, clock = client(lambda r: httpx.Response(429))
    with pytest.raises(FmpError, match=r"still failing after 5 retries \(HTTP 429\)"):
        c.get("profile", symbol="AAPL")
    assert [s for s in clock.slept if s >= 2] == [2, 4, 8, 16, 32]


def test_network_errors_are_retried():
    def handler(request):
        raise httpx.ConnectError("connection dropped")

    c, _ = client(handler)
    with pytest.raises(FmpError, match="network error ConnectError"):
        c.get("profile")


def test_rate_limit_spaces_calls_evenly():
    c, clock = client(ok, rate=120)                                # 120 per minute = one every 0.5 seconds
    for _ in range(5):
        c.get("profile", symbol="A")
    assert clock.slept == [0.5, 0.5, 0.5, 0.5] and clock.t == 2.0


def test_get_many_keeps_order_and_skips_single_failures():
    def handler(request):
        if request.url.params["symbol"] == "BAD":
            return httpx.Response(404)
        return ok(request)

    c, _ = client(handler, rate=6000)
    out = c.get_many("profile", [{"symbol": s} for s in ("A", "BAD", "C")], workers=3)
    assert [p["symbol"] for p, _ in out] == ["A", "BAD", "C"]
    assert out[0][1][0]["symbol"] == "A" and out[1][1] is None and out[2][1][0]["symbol"] == "C"
    with pytest.raises(FmpError):
        c.get_many("profile", [{"symbol": "BAD"}], on_error="raise")
    assert c.get_many("profile", []) == []


def test_get_many_does_not_hide_restricted():
    c, _ = client(lambda r: httpx.Response(402), rate=6000)
    with pytest.raises(Restricted):
        c.get_many("eod-bulk", [{"date": "2026-11-17"}, {"date": "2026-11-18"}])


def test_get_many_says_how_far_it_is_every_30_seconds():
    said = []
    c, _ = client(ok, rate=6)                                   # one call every 10 seconds on the fake clock
    c.set_progress(said.append)
    c.get_many("profile", [{"symbol": f"S{i}"} for i in range(10)], workers=1)
    assert said == ["  profile: 4 of 10 calls, about 1 min left", "  profile: 7 of 10 calls, about 1 min left"]
    c.set_progress(None)
    c.get_many("profile", [{"symbol": f"S{i}"} for i in range(10)], workers=1)
    assert len(said) == 2                                      # no progress set: nothing said


def test_recorder_sees_every_successful_response():
    seen = []
    c, _ = client(ok, recorder=lambda endpoint, params, data: seen.append((endpoint, params, data)))
    c.get("profile", symbol="AAPL")
    assert seen == [("profile", {"symbol": "AAPL"}, [{"symbol": "AAPL", "n": 1}])]


def test_the_budget_counts_only_this_run():
    """#369 item 3, Allen 2026-12-06: the limit is per run (per client), not a 30-day ledger. Over it the next call is
    refused; a new client (the next run) starts from zero."""
    c, _ = client(ok)
    c.get("profile", symbol="AAPL")
    capped, _ = client(ok, budget_bytes=c.bytes)
    assert capped.get("profile", symbol="AAPL")                       # under the limit before this call
    with pytest.raises(BudgetExceeded, match="this run has received"):
        capped.get("profile", symbol="AAPL")
    capped.close()
    again, _ = client(ok, budget_bytes=c.bytes)
    assert again.get("profile", symbol="AAPL")                        # the next run starts from zero


def test_chunks_and_date_windows():
    assert chunks(list(range(5)), 2) == [[0, 1], [2, 3], [4]]
    w = date_windows(date(2000, 1, 1), date(2026, 11, 18))
    assert w[0][0] == date(2000, 1, 1) and w[-1][1] == date(2026, 11, 18) and len(w) == 2
    assert all((hi - lo).days <= 7300 for lo, hi in w)             # each range is at most about 19 years
    assert all(w[i][1] < w[i + 1][0] for i in range(len(w) - 1))   # no overlap
    assert date_windows(date(2026, 1, 1), date(2025, 1, 1)) == []


def test_429_halves_the_rate_once_per_burst_and_not_below_the_floor():
    """FMP's cheaper plans allow fewer calls a minute than FMP_RATE: each 429 burst halves the rate for the rest of the run."""
    answers = iter([429, 429, 200])
    c, clock = client(lambda r: httpx.Response(next(answers), json=[]), rate=600)
    c.get("profile", symbol="AAPL")
    assert c.rate == 300                                           # the second 429 came 2 s later: same burst, halved once
    clock.t += 31
    answers = iter([429, 200])
    c.get("profile", symbol="AAPL")
    assert c.rate == 150
    for _ in range(5):
        clock.t += 31
        answers = iter([429, 200])
        c.get("profile", symbol="AAPL")
    assert c.rate == 30                                            # MIN_RATE


def test_kept_answers_are_given_back_without_a_call(tmp_path):
    from quantlab.data.providers import answers as A
    sent = []

    def handler(request):
        sent.append(request.url.params["symbol"])
        return ok(request)

    c, _ = client(handler)
    c.set_answers(A.for_day(tmp_path, "2026-12-14"))
    c.get("profile", symbol="AAPL")
    seen = []
    again, _ = client(handler, recorder=lambda e, p, d: seen.append((e, p)))     # a rerun: a new process, same day
    again.set_answers(A.for_day(tmp_path, "2026-12-14"))
    assert again.get("profile", symbol="AAPL") == [{"symbol": "AAPL", "n": 1}] and sent == ["AAPL"]
    assert seen == [("profile", {"symbol": "AAPL"})] and again.calls == 0      # still archived, not counted as a call
    again.get("profile", symbol="MSFT")
    assert sent == ["AAPL", "MSFT"]
    assert len(A.for_day(tmp_path, "2026-12-14")) == 2
    assert len(A.for_day(tmp_path, "2026-12-14", fresh=True)) == 0             # --fresh: ask again
    A.for_day(tmp_path, "2026-12-14").put("profile", {"symbol": "X"}, [])
    assert len(A.for_day(tmp_path, "2026-12-15")) == 0 and not (tmp_path / A.ROOT / "2026-12-14").exists()
