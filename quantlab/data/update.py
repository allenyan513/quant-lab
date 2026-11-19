"""每日更新（契约 K10）：把数据仓库更新到某个交易日的收盘。

一次更新是一个整体：全部取完、检查通过，最后一步才提交新版本。中途任何地方出错，数据仓库保持原样。
重复调用是安全的：已经更新到那一天就什么都不做。

顺序：
  1. 证券：对上今天的名单，新出现的发编号，改代码的改代码
  2. 价格：全部在跟踪的证券，重取最近 5 个交易日到今天（FMP 事后的更正、漏跑的日子都由这一步带进来）
  3. 交易日历
  4. 拆股和分红
  5. 市值：同价格，重取最近 5 个交易日到今天
  6. 财务报表：最近有公告的、逾期没报的、轮到复查的
  7. 检查。阻断级不通过：不提交，抛 DataCheckFailed
  8. 提交

这里不碰数据库。把检查结果和运行记录写进数据库是调用方（M5 的流水线）的事，所以本地没有数据库也能跑。
"""
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import pandas as pd

from quantlab.contracts.errors import DataCheckFailed, DataNotReady, QuantLabError
from quantlab.core import NY
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient
from quantlab.data.ingest import Context, current_symbols, prices, securities, statements
from quantlab.data.quality import CheckResult, blocking_failures, run_checks
from quantlab.data.store import Store, Txn

HEAL_SESSIONS = 5                  # 每天重取最近几个交易日的价格
SETTLE = timedelta(minutes=30)     # 收盘后等这么久才接受当天的数据（盘中接口里就有"今天"的半截数据）
NEW_HISTORY_DAYS = 3 * 366         # 新出现的证券往回取多久的历史
RECHECK_GROUPS = 60                # 财报复查：每天查 1/60 的证券，60 个交易日轮一遍（发现重述）
OVERDUE_GROUPS = 5                 # 逾期没报的：每天查其中的 1/5，免得一直报不出来的公司天天白查
MIN_COVERAGE = 0.90


@dataclass(frozen=True)
class UpdateReport:
    day: date                               # 更新到哪个交易日
    version: str                            # 提交后的数据版本
    rows: dict[str, int] = field(default_factory=dict)       # 每张表这次写了多少行
    checks: list[CheckResult] = field(default_factory=list)
    fmp_calls: int = 0
    fmp_bytes: int = 0
    issues: list[dict] = field(default_factory=list)         # 要人看的问题（调用方写进 data_issues）


def updated_through(store: Store) -> date | None:
    """数据更新到了哪个交易日：calendar 表的最后一天。数据仓库是空的返回 None。"""
    last = store.info("calendar")["max_date"]
    return date.fromisoformat(last) if last else None


def update(store: Store, day: date, settings: Settings, reviews=None, *, fmp: FmpClient | None = None,
           now: datetime | None = None, log=print, discover: bool = True) -> UpdateReport:
    """把数据更新到 day 这个交易日的收盘。
    成功：提交一个新版本并返回报告。
    FMP 还没有 day 的收盘数据（或者 day 还没收盘）：抛 DataNotReady，不提交。
    阻断级检查不过：抛 DataCheckFailed（带检查结果），不提交。
    store 里已经更新到 day 或更晚：不做事，返回当前版本的报告。
    reviews：人工复核的判决，A 阶段还用不到。fmp、now：测试时传假的。
    discover=False：不去对全市场的名单，只更新数据仓库里已有的证券（只装了一部分证券的试验仓库用）。"""
    done = updated_through(store)
    if done is None:
        raise QuantLabError("数据仓库是空的。先做首次装载：ql data load")
    if done >= day:
        return UpdateReport(done, store.version)
    if not cal.is_session(day):
        raise QuantLabError(f"{day} 不是交易日")
    now = (now or datetime.now(NY)).astimezone(NY)
    settled = datetime.combine(day, cal.close_time(day), NY) + SETTLE
    if now < settled:
        raise DataNotReady(f"{day} 的收盘数据要到美东 {settled:%H:%M} 以后才取（现在 {now:%m-%d %H:%M}）")

    txn = store.begin(note=f"每日更新 {day}")
    recorder = Recorder()
    own = fmp is None
    fmp = fmp or FmpClient(settings.fmp_api_key, settings.fmp_rate, int(settings.fmp_budget_gb * 1024 ** 3),
                           usage_path=store.root / "raw" / "fmp" / "_usage.json")
    fmp.set_recorder(recorder)
    ctx = Context(store=store, txn=txn, fmp=fmp, day=day, log=log)
    try:
        before = set(ctx.read("securities", ["sid"])["sid"])
        if discover:
            securities.run(ctx, prev_day=done)
        sec, sym = ctx.read("securities"), ctx.read("symbols")
        symbols = tracked_symbols(sec, sym)
        new_sids = set(sec["sid"]) - before

        # 价格
        first = cal.sessions_between(done - timedelta(days=20), done)[-HEAL_SESSIONS:][0]
        px, failed = prices.fetch_prices(fmp, symbols, first, day)
        new_symbols = {s: sid for s, sid in symbols.items() if sid in new_sids}
        if new_symbols:
            history, _ = prices.fetch_prices(fmp, new_symbols, day - timedelta(days=NEW_HISTORY_DAYS), day)
            px = pd.concat([history, px], ignore_index=True).drop_duplicates(["sid", "date"], keep="last")
        ctx.failed += failed
        _require_day(px, symbols, day, done)
        old = store.read("prices_daily", ["sid", "date", "close"], "date >= ? and date <= ?", [first, done])
        restated = prices.restated(old, px)
        ctx.write("prices_daily", px)
        log(f"价格：{len(symbols):,} 只证券，{first} 到 {day}，{len(px):,} 行；取不到 {len(failed)} 只")

        # 交易日历
        spy = symbols["SPY"]
        sessions = sorted(d.date() for d in px.loc[(px["sid"] == spy) & (px["date"] > pd.Timestamp(done)), "date"])
        ctx.write("calendar", pd.DataFrame({"date": sessions, "is_half_day": [cal.is_half_day(d) for d in sessions]}))

        # 新证券：从第一个有价格的日子起就"存在"
        if new_sids:
            first_price = px[px["sid"].isin(new_sids)].groupby("sid")["date"].min()
            sec_fix, sym_fix = securities.set_first_dates(sec, sym, first_price)
            ctx.write("securities", sec_fix)
            txn.write("symbols", sym_fix)

        # 拆股和分红
        splits, dividends = prices.fetch_recent_actions(fmp, symbols, first - timedelta(days=7), day)
        if new_symbols:
            s2, d2 = prices.fetch_actions(fmp, new_symbols, day - timedelta(days=NEW_HISTORY_DAYS), day)
            splits, dividends = pd.concat([splits, s2]), pd.concat([dividends, d2])
        ctx.write("splits", splits.drop_duplicates(["sid", "date"]))
        ctx.write("dividends", dividends.drop_duplicates(["sid", "ex_date"]))

        # 市值：和价格一样，对全部在跟踪的证券重取最近几个交易日到今天（历史市值接口，和装载用的是同一个）。
        # 不用 market-capitalization-batch：它和即时报价一样，有 14% 的证券和历史接口对不上
        # （加拿大的银行用加元、BRK-B 只算 B 股、TSLA 多了两成），2026-11-18 全市场核对时发现的。
        old_symbols = {s: sid for s, sid in symbols.items() if sid not in new_sids}
        caps = prices.fetch_cap_history(fmp, old_symbols, first, day)
        if new_symbols:
            caps = pd.concat([caps, prices.fetch_cap_history(fmp, new_symbols, day - timedelta(days=NEW_HISTORY_DAYS), day)])
        caps = caps.drop_duplicates(["sid", "date"], keep="last")
        ctx.write("market_cap", prices.cap_rows(caps, px, ctx.read("splits"), _last_shares(store, first)))

        # 财报
        todo = _statements_due(ctx, symbols, sec, new_sids, done)
        if todo:
            fresh, failed_statements = statements.fetch(fmp, todo)
            existing = ctx.read("statements", where="sid in (select unnest(?::integer[]))", params=[list(todo.values())])
            ctx.write("statements", statements.merge_versions(existing, fresh, day))
            log(f"财报：查了 {len(todo):,} 只证券，写入 {ctx.rows.get('statements', 0):,} 行；取不到 {len(failed_statements)} 只")

        # 检查，提交
        checks = run_checks(txn.preview(), day, failed=len(failed), tracked=len(symbols), restated=restated)
        if blocking_failures(checks):
            raise DataCheckFailed(checks)
        recorder.flush(txn)
        version = txn.commit()
    except BaseException:
        txn.abort()
        raise
    finally:
        if own:
            fmp.close()
    return UpdateReport(day, version, dict(ctx.rows), checks, fmp.calls, fmp.bytes, list(ctx.issues))


def tracked_symbols(securities_df: pd.DataFrame, symbols_df: pd.DataFrame) -> dict[str, int]:
    """要取数据的证券：FMP 的代码 -> sid。普通股（不含 ADR）和基准 ETF 里还没退市的。"""
    alive = securities.tracked(securities_df)
    alive = alive[alive["last_date"].isna()]
    current = current_symbols(symbols_df)
    current = current[current.isin(alive["sid"])]
    return {str(s): int(sid) for s, sid in current.items()}


def _require_day(px: pd.DataFrame, symbols: dict[str, int], day: date, done: date) -> None:
    """FMP 有没有 day 的数据：SPY 有这一天，而且这一天有价格的证券数不低于前一个交易日的九成。"""
    if "SPY" not in symbols:
        raise QuantLabError("数据仓库里没有 SPY（基准 ETF 应该在首次装载时建好）")
    by_day = px.groupby("date")["sid"].nunique()
    today, prev = int(by_day.get(pd.Timestamp(day), 0)), int(by_day.get(pd.Timestamp(done), 0))
    has_spy = ((px["sid"] == symbols["SPY"]) & (px["date"] == pd.Timestamp(day))).any()
    if not has_spy or today < MIN_COVERAGE * prev:
        raise DataNotReady(f"FMP 还没有 {day} 的收盘数据（SPY {'有' if has_spy else '没有'}；"
                           f"有价格的证券 {today:,} 只，前一个交易日 {prev:,} 只）")


def _last_shares(store: Store, done: date) -> pd.DataFrame:
    """每只证券到 done 为止最后一次已知的股本：列 sid、date、shares。只往回找 30 天。"""
    return store.sql("""
        select sid, date, shares from (
            select sid, date, shares, row_number() over (partition by sid order by date desc) as rn
            from market_cap where date <= ? and date >= ?::date - 30 and shares is not null
        ) where rn = 1""", [done, done])


def _statements_due(ctx: Context, symbols: dict[str, int], sec: pd.DataFrame, new_sids: set, done: date) -> dict[str, int]:
    """今天要查哪些证券的财报：最近有公告的、逾期没报的（轮着查）、轮到复查的、新出现的。基准 ETF 不查。"""
    etfs = set(sec.loc[sec["security_type"] == "etf", "sid"])
    companies = {s: sid for s, sid in symbols.items() if sid not in etfs}
    turn = len(cal.sessions_between(date(2020, 1, 1), ctx.day))             # 一个随交易日递增的序号
    span = {"from": (done - timedelta(days=3)).isoformat(), "to": ctx.day.isoformat()}
    announced = {x.get("symbol") for x in ctx.fmp.get("earnings-calendar", **span) if x.get("epsActual") is not None}
    have = ctx.read("statements", ["sid", "freq", "period_end"])
    late = set(statements.overdue(have, list(companies.values()), ctx.day))
    due = {}
    for symbol, sid in companies.items():
        if (symbol in announced or sid in new_sids or sid % RECHECK_GROUPS == turn % RECHECK_GROUPS
                or (sid in late and sid % OVERDUE_GROUPS == turn % OVERDUE_GROUPS)):
            due[symbol] = sid
    return due


class Recorder:
    """把这次更新里每个成功的响应攒起来，提交前按接口写成留档文件。放弃更新时一起丢掉。"""

    def __init__(self):
        self._by_endpoint: dict[str, list[dict]] = {}

    def __call__(self, endpoint: str, params: dict, data) -> None:
        self._by_endpoint.setdefault(endpoint, []).append({"params": params, "data": data})

    def flush(self, txn: Txn) -> None:
        for endpoint, lines in self._by_endpoint.items():
            txn.raw(endpoint, lines)
        self._by_endpoint = {}
