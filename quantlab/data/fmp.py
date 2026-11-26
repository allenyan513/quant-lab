"""FMP 客户端：限速、重试、流量记账、原始响应留档。

只管"怎么调"，不管"调什么、怎么解释"：每个数据集调哪个接口、返回的字段怎么变成表，在 quantlab/data/ingest/ 里。

关于套餐：批量接口（eod-bulk 等）不能用，调了是 402 -> Restricted。
能一次取多只证券的只有 batch-quote 这一类"当前报价"接口，一次最多约 1,000 个代码（再多网址太长）。
历史接口每次最多返回 5,000 行，不带 from/to 时只给最近几年，所以调历史接口一定要带日期范围。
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

from quantlab.contracts.errors import QuantLabError

BASE = "https://financialmodelingprep.com/stable/"
RETRIES = 5
BATCH_SYMBOLS = 800          # 一次 batch-quote 放多少个代码：1,000 个能过，留些余量
MAX_ROWS = 5000              # 历史接口一次最多返回的行数


class FmpError(QuantLabError):
    """FMP 返回了错误，或者重试之后仍然失败。"""

    def __init__(self, endpoint: str, message: str):
        self.endpoint = endpoint
        super().__init__(f"FMP {endpoint}: {message}")


class Restricted(FmpError):
    """套餐不包含这个接口（HTTP 402）。"""

    def __init__(self, endpoint: str):
        super().__init__(endpoint, "endpoint not included in the plan (402)")


class BudgetExceeded(FmpError):
    """30 天滚动流量超过了设定的上限。"""


class FmpClient:
    def __init__(self, api_key: str, rate: int = 120, budget_bytes: int | None = None, usage_path: Path | None = None,
                 recorder: Callable[[str, dict, object], None] | None = None,
                 transport: httpx.BaseTransport | None = None, sleep: Callable[[float], None] = time.sleep,
                 clock: Callable[[], float] = time.monotonic, today: Callable[[], date] = date.today):
        """rate：每分钟最多调用几次。budget_bytes：30 天滚动流量的上限，超了抛 BudgetExceeded；None = 不限。
        usage_path：流量账本的文件（每天用了多少字节），跨进程累计；None = 只在内存里记这一次运行的。
        recorder：每个成功的响应调一次 (接口, 参数, 内容)，用来把原始响应留档。
        transport、sleep、clock、today：测试时换成假的。"""
        if not api_key:
            raise FmpError("-", "no FMP API key (environment variable FMP_API_KEY)")
        self._key = api_key
        self._http = httpx.Client(base_url=BASE, timeout=90, transport=transport)
        self._gap = 60.0 / max(rate, 1)
        self._sleep, self._clock, self._today = sleep, clock, today
        self._lock = threading.Lock()
        self._next = 0.0                      # 下一次调用最早什么时候可以发
        self._budget, self._usage_path = budget_bytes, usage_path
        self._usage = self._load_usage()
        self._recorder = recorder
        self.calls, self.bytes = 0, 0         # 这个对象发出的调用次数和收到的字节数

    def get(self, endpoint: str, **params) -> list | dict:
        """调一个接口，返回解析好的 JSON。429 和 5xx 自动退避重试；402 抛 Restricted。"""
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
                self._sleep(min(60, 2 ** attempt * 2))        # 2、4、8、16、32 秒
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
        """并发调同一个接口，返回 [(参数, 结果)]，顺序和 params_list 一样。
        skip：单个失败返回 None，不影响其他的（每日更新里一只证券取不到，不该让整个更新失败）。
        Restricted 和 BudgetExceeded 不算"单个失败"，照样抛出：它们对每一个调用都成立。"""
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
        """换一个留档的去处。每个事务用自己的，放弃事务时它攒的东西一起丢掉。"""
        self._recorder = recorder

    def close(self) -> None:
        self._save_usage()
        self._http.close()

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()

    # —— 限速 ——

    def _wait(self) -> None:
        """把调用均匀地排开：相邻两次至少隔 60/rate 秒。多个线程共用。"""
        with self._lock:
            now = self._clock()
            at = max(now, self._next)
            self._next = at + self._gap
        if at > now:
            self._sleep(at - now)

    # —— 流量记账 ——

    def usage_30d(self) -> int:
        """最近 30 天用掉的字节数（含这一次运行）。"""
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
            return {}                         # 账本坏了：从零记起，不让它挡住更新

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
    """把一段日期切成几段，每段的交易日不超过一次调用能返回的行数。按一年 252 个交易日保守估算。"""
    span = timedelta(days=int(sessions_per_call / 252 * 365) - 30)
    out, lo = [], first
    while lo <= last:
        hi = min(last, lo + span)
        out.append((lo, hi))
        lo = hi + timedelta(days=1)
    return out
