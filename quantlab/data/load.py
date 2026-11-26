"""首次装载和历史回填：把一段历史一次性装进数据仓库。

和每日更新用同一套接入器，只是按证券分批、范围是一段历史：
  1. 证券：取今天的名单，给还没有的代码发编号（每个代码一次 profile）
  2. 分批（默认 200 只一批），每批一个事务、一次提交：价格、拆股和分红、市值、季度报表
  3. 交易日历：SPY 有价格的日子

能中断后接着跑：每批提交以后在 <数据目录>/raw/_load.json 里记下做完了哪些证券，重跑时跳过它们。
装载的范围往前扩（比如先装 3 年，以后回填到 2006 年）时，换一个 first 就会重新装全部证券。

装载的历史里，报表都是版本 1，known_date 来自 FMP 现在给的接收时间：看不到重述。这是已知的偏差。
"""
import json
from datetime import date, datetime, timedelta

import pandas as pd

from quantlab.contracts.errors import QuantLabError
from quantlab.core import NY
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient, FmpError, chunks
from quantlab.data.ingest import BENCHMARKS, Context, current_symbols, fx, prices, securities, statements
from quantlab.data.store import Store
from quantlab.data.update import SETTLE, Recorder, tracked_symbols

BATCH = 200
EXTRA_QUARTERS = 12              # 利润稳定性要 8 个季度、SUE 要 12 个：装载范围的起点之前也要有财报
MAX_BATCH_FAILURES = 0.2         # 一批里取不到的超过这个比例：不是个别代码的问题，停下来


def last_settled_session(now: datetime | None = None) -> date:
    """现在能放心取到收盘数据的最后一个交易日。"""
    now = (now or datetime.now(NY)).astimezone(NY)
    d = now.date()
    if cal.is_session(d) and now >= datetime.combine(d, cal.close_time(d), NY) + SETTLE:
        return d
    return cal.prev_session(d)


def load(root, settings: Settings, first: date, last: date | None = None, only: list[str] | None = None, *,
         fmp: FmpClient | None = None, now: datetime | None = None, batch: int = BATCH, log=print) -> str:
    """把 first..last 的历史装进 root 下的数据仓库（没有就新建）。返回装完以后的数据版本。
    last 默认是最后一个已经收盘的交易日。only：只装这些代码（FMP 的写法），试跑用；基准 ETF 总是会装。"""
    last = last or last_settled_session(now)
    if first > last:
        raise QuantLabError(f"Load range is empty: {first} to {last}")
    store = Store.init(root)
    own = fmp is None
    fmp = fmp or FmpClient(settings.fmp_api_key, settings.fmp_rate, int(settings.fmp_budget_gb * 1024 ** 3),
                           usage_path=store.root / "raw" / "fmp" / "_usage.json")
    try:
        store = _load_securities(store, fmp, last, only, log)
        sec, sym = store.read("securities"), store.read("symbols")
        symbols = tracked_symbols(sec, sym)
        if only is not None:
            symbols = {s: sid for s, sid in symbols.items() if s in set(only) | set(BENCHMARKS)}
        progress = _Progress(store.root / "raw" / "_load.json", first, last)
        if progress.resumed:
            first, last = progress.first, progress.last
            log(f"Resuming the last load: same range {first} to {last}, {len(progress.done):,} securities already loaded")
        todo = [s for s in symbols if symbols[s] not in progress.done]
        log(f"Load {first} to {last}: {len(symbols):,} securities, {len(todo):,} not loaded yet")
        quarters = -(-(last - first).days // 91) + EXTRA_QUARTERS      # 范围里的季度数，再往前多取 3 年
        for i, part in enumerate(chunks(todo, batch), 1):
            store, failed = _load_batch(store, fmp, {s: symbols[s] for s in part}, first, last, quarters, log)
            if len(failed) > max(2, MAX_BATCH_FAILURES * len(part)):
                raise FmpError("load", f"Batch {i}: {len(failed)} of {len(part)} securities could not be fetched, stopping. "
                                       f"What is already loaded is kept; find the cause and rerun to continue")
            progress.add([symbols[s] for s in part if s not in failed])      # 取不到的不记，重跑时再试
            log(f"  Batch {i} ({len(part)} securities) done, {fmp.calls:,} calls and {fmp.bytes / 1e6:,.0f} MB so far"
                + (f"; {len(failed)} could not be fetched: {', '.join(sorted(failed)[:8])}" if failed else ""))
        store = _load_calendar(store, first, last)
        store = _load_fx(store, fmp, first, last, log)
    finally:
        if own:
            fmp.close()
    return store.version


def _load_securities(store: Store, fmp: FmpClient, day: date, only: list[str] | None, log) -> Store:
    current = current_symbols(store.read("symbols"))
    if only is not None:
        wanted = list(dict.fromkeys([*BENCHMARKS, *only]))
    else:
        listing = securities.fetch_listing(fmp)
        wanted = list(dict.fromkeys([*BENCHMARKS, *securities.EXTRA, *listing["symbol"]]))
    unknown = [s for s in wanted if s not in current.index]
    if not unknown:
        return store
    txn = store.begin(f"Load: security list ({len(unknown)} new symbols)")
    profiles = securities.fetch_profiles(fmp, unknown)
    existing = store.read("securities", ["sid"])
    next_sid = int(existing["sid"].max()) + 1 if len(existing) else 1
    sec, sym = securities.new_rows(profiles, next_sid, day)
    txn.append("securities", sec)
    txn.append("symbols", sym)
    missing = sorted(set(unknown) - set(profiles["symbol"]))
    log(f"Securities: {len(sec):,} added" + (f"; no profile for {len(missing)} symbols ({', '.join(missing[:8])})" if missing else ""))
    return Store(store.root, txn.commit())


def _load_batch(store: Store, fmp: FmpClient, symbols: dict[str, int], first: date, last: date, quarters: int,
                log) -> tuple[Store, set[str]]:
    """装一批证券，提交。返回 (新版本的 Store, 取不到的代码)。"""
    txn = store.begin(f"Load: {len(symbols)} securities, {first} to {last}")
    recorder = Recorder()
    fmp.set_recorder(recorder)
    ctx = Context(store=store, txn=txn, fmp=fmp, day=last, log=log)
    try:
        px, failed_prices = prices.fetch_prices(fmp, symbols, first, last)
        failed = set(failed_prices)
        ctx.write("prices_daily", px)
        splits, dividends = prices.fetch_actions(fmp, symbols, first, last)
        ctx.write("splits", splits)
        ctx.write("dividends", dividends)
        caps = prices.fetch_cap_history(fmp, symbols, first, last)
        no_seed = pd.DataFrame(columns=["sid", "date", "shares"])
        ctx.write("market_cap", prices.cap_rows(caps, px, splits, no_seed))

        sec = ctx.read("securities")
        etfs = set(sec.loc[sec["security_type"] == "etf", "sid"])
        companies = {s: sid for s, sid in symbols.items() if sid not in etfs}
        if companies:
            fresh, failed_statements = statements.fetch(fmp, companies, "Q", quarters)
            failed |= set(failed_statements)
            fresh = fresh[fresh["known_date"] <= pd.Timestamp(last)]        # 还没到可知日子的不要
            existing = ctx.read("statements", where="sid in (select unnest(?::integer[]))",
                                params=[list(companies.values())])
            add = statements.merge_versions(existing, fresh, last)
            ctx.write("statements", add[add["version"] == 1])        # 装载历史不产生"重述"：已有的报告期不动

        if len(px):                                           # 证券从第一个有价格的日子起就"存在"
            first_price = px.groupby("sid")["date"].min()
            sec_fix, sym_fix = securities.set_first_dates(sec, ctx.read("symbols"), first_price)
            ctx.write("securities", sec_fix)
            txn.write("symbols", sym_fix)
        recorder.flush(txn)
        version = txn.commit()
    except BaseException:
        txn.abort()
        raise
    return Store(store.root, version), failed


def _load_calendar(store: Store, first: date, last: date) -> Store:
    """交易日历 = SPY 有价格的日子。"""
    days = store.sql("select distinct p.date from prices_daily p join symbols y on y.sid = p.sid "
                     "where y.symbol_fmp = 'SPY' and p.date >= ? and p.date <= ? order by 1", [first, last])["date"]
    if days.empty:
        raise QuantLabError("SPY has no prices after the load, so the trading calendar cannot be built")
    txn = store.begin("Load: trading calendar")
    txn.append("calendar", pd.DataFrame({"date": days, "is_half_day": [cal.is_half_day(d.date()) for d in days]}))
    return Store(store.root, txn.commit())


def _load_fx(store: Store, fmp: FmpClient, first: date, last: date, log) -> Store:
    """报表里出现过的币种（不含美元），first..last 的汇率。已经有的币种不重取（续跑时）。"""
    used = fx.used_currencies(store.read("statements", ["currency"]))
    todo = [c for c in used if c not in set(store.read("fx_daily", ["currency"])["currency"])]
    if not todo:
        return store
    recorder = Recorder()
    fmp.set_recorder(recorder)
    rows, failed = fx.fetch(fmp, todo, first, last)
    txn = store.begin(f"Load: FX ({len(todo)} foreign currencies)")
    if len(rows):
        txn.append("fx_daily", rows)
    recorder.flush(txn)
    log(f"FX: {len(todo)} foreign currencies, {len(rows):,} rows" + (f"; could not fetch {', '.join(failed)}" if failed else ""))
    return Store(store.root, txn.commit())


class _Progress:
    """装到哪了：{"first": 装载范围的起点, "last": 终点, "done": [装完的 sid]}。

    接着上次装的条件：上次的起点不晚于这次要的起点（上次装的范围盖得住这次要的）。
    所以隔了几天再续跑、默认的起点往后挪了几天，照样接得上；起点往前扩（回填更早的历史）才从头来。
    接上的时候沿用上次的起点和终点，这样每只证券装的是同一段。之后的日子由每日更新补。"""

    def __init__(self, path, first: date, last: date):
        self.path, self.first, self.last = path, first, last
        self.done: set[int] = set()
        self.resumed = False
        if path.exists():
            saved = json.loads(path.read_text())
            saved_first = date.fromisoformat(saved["first"]) if saved.get("first") else None
            if saved_first is not None and saved_first <= first and saved.get("done"):
                self.first, self.resumed = saved_first, True
                self.last = date.fromisoformat(saved["last"]) if saved.get("last") else last
                self.done = set(saved["done"])

    def add(self, sids: list[int]) -> None:
        self.done |= set(sids)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"first": self.first.isoformat(), "last": self.last.isoformat(),
                                         "done": sorted(self.done)}))


def default_first(years: int = 3, now: datetime | None = None) -> date:
    return last_settled_session(now) - timedelta(days=years * 366)
