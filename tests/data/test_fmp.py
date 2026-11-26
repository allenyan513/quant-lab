"""FMP client: rate limiting, retries, traffic accounting, archiving. Uses a fake transport layer and never touches the real FMP."""
import json
from datetime import date

import httpx
import pytest

from quantlab.data.fmp import BudgetExceeded, FmpClient, FmpError, Restricted, chunks, date_windows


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


def test_recorder_sees_every_successful_response():
    seen = []
    c, _ = client(ok, recorder=lambda endpoint, params, data: seen.append((endpoint, params, data)))
    c.get("profile", symbol="AAPL")
    assert seen == [("profile", {"symbol": "AAPL"}, [{"symbol": "AAPL", "n": 1}])]


def test_usage_ledger_persists_and_enforces_the_budget(tmp_path):
    path = tmp_path / "raw" / "_usage.json"
    day = [date(2026, 11, 18)]
    c, _ = client(ok, usage_path=path, today=lambda: day[0])
    c.get("profile", symbol="AAPL")
    c.close()
    used = json.loads(path.read_text())
    assert list(used) == ["2026-11-18"] and used["2026-11-18"] == c.bytes

    again, _ = client(ok, usage_path=path, today=lambda: day[0], budget_bytes=c.bytes)     # the ledger continues from last time
    assert again.usage_30d() == c.bytes
    with pytest.raises(BudgetExceeded, match="over the"):
        again.get("profile", symbol="AAPL")
    day[0] = date(2026, 12, 19)                                    # 31 days later: the old traffic rolls out of the window
    assert again.usage_30d() == 0 and again.get("profile", symbol="AAPL")


def test_broken_ledger_does_not_block(tmp_path):
    path = tmp_path / "_usage.json"
    path.write_text("not JSON")
    c, _ = client(ok, usage_path=path)
    assert c.usage_30d() == 0 and c.get("profile", symbol="A")


def test_chunks_and_date_windows():
    assert chunks(list(range(5)), 2) == [[0, 1], [2, 3], [4]]
    w = date_windows(date(2000, 1, 1), date(2026, 11, 18))
    assert w[0][0] == date(2000, 1, 1) and w[-1][1] == date(2026, 11, 18) and len(w) == 2
    assert all((hi - lo).days <= 7300 for lo, hi in w)             # each range is at most about 19 years
    assert all(w[i][1] < w[i + 1][0] for i in range(len(w) - 1))   # no overlap
    assert date_windows(date(2026, 1, 1), date(2025, 1, 1)) == []
