"""每日更新：把数据仓库更新到某个交易日的收盘。

一次更新是一个整体：全部取完、检查通过，最后一步才提交新版本。中途任何地方出错，数据仓库保持原样。
重复调用是安全的：已经更新到那一天就什么都不做。

顺序：
  1. 证券：对上今天的名单，新出现的发编号，改代码的改代码
  2. 价格：全部在跟踪的证券，重取最近 5 个交易日到今天（FMP 事后的更正、漏跑的日子都由这一步带进来）
  3. 交易日历
  4. 拆股和分红
  5. 市值：同价格，重取最近 5 个交易日到今天
  6. 财务报表（季度和年度）：最近有公告的、逾期没报的、轮到复查的；汇率（报表里出现过的币种）
  7. 财报公告、评级变动（全市场各一两次调用）；一致预期、行业（轮着取一部分证券）
  8. 退市：价格断了 5 个交易日、名单里也没有了的
  8½. Fama-French 因子（不是 FMP）：每周第一个交易日，或表还没有时。取不到只记问题，不拦更新
  9. 检查（含抽 200 只核对复权）。阻断级不通过：不提交，抛 DataCheckFailed
  10. 提交

这里不碰数据库。把检查结果和运行记录写进数据库是调用方（每日流水线）的事，所以本地没有数据库也能跑。
"""
import zipfile
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta

import pandas as pd

from quantlab.contracts.errors import DataCheckFailed, DataNotReady, QuantLabError
from quantlab.core import NY
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient
from quantlab.data.ingest import (
    Context,
    current_symbols,
    delistings,
    earnings,
    estimates,
    french,
    fx,
    prices,
    ratings,
    sectors,
    securities,
    statements,
)
from quantlab.data.portal import DataPortal
from quantlab.data.quality import CheckResult, blocking_failures, compare_adjusted, run_checks
from quantlab.data.store import Store, Txn

HEAL_SESSIONS = 5                  # 每天重取最近几个交易日的价格
SETTLE = timedelta(minutes=30)     # 收盘后等这么久才接受当天的数据（盘中接口里就有"今天"的半截数据）
NEW_HISTORY_DAYS = 3 * 366         # 新出现的证券往回取多久的历史
RECHECK_GROUPS = 60                # 财报复查：每天查 1/60 的证券，60 个交易日轮一遍（发现重述）
OVERDUE_GROUPS = 5                 # 逾期没报的：每天查其中的 1/5，免得一直报不出来的公司天天白查
MIN_COVERAGE = 0.90
ADJUST_SAMPLE = 200                # 每天抽多少只证券核对复权
ANNUAL_LIMIT = 4                   # 每次取最近几期年报
PENDING_SESSIONS = 2               # FMP 给的拆股日在最近这几个交易日里、价格还没按比例跳的：先不写，以后每天再看
REDATE_SESSIONS = 5                # 价格没在 FMP 给的那天跳：在前后这么多个交易日里找真正跳了的那天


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
           now: datetime | None = None, log=print, discover: bool = True,
           french_get: "french.Fetcher | None" = None) -> UpdateReport:
    """把数据更新到 day 这个交易日的收盘。
    成功：提交一个新版本并返回报告。
    FMP 还没有 day 的收盘数据（或者 day 还没收盘）：抛 DataNotReady，不提交。
    阻断级检查不过：抛 DataCheckFailed（带检查结果），不提交。
    store 里已经更新到 day 或更晚：不做事，返回当前版本的报告。
    reviews：人工复核的判决（quality.Reviews），可疑值的提醒只算没判过的。fmp、now：测试时传假的。
    discover=False：不去对全市场的名单，只更新数据仓库里已有的证券（只装了一部分证券的试验仓库用）。
    french_get：下载 Fama-French 文件的函数。不传时：用真的 FMP（fmp 没传）就真的下载；传了假的 fmp 就不取，
    这样已有的测试不会连网。"""
    done = updated_through(store)
    if done is None:
        raise QuantLabError("The data store is empty. Do the first load first: ql data load")
    if done >= day:
        return UpdateReport(done, store.version)
    if not cal.is_session(day):
        raise QuantLabError(f"{day} is not a trading day")
    now = (now or datetime.now(NY)).astimezone(NY)
    settled = datetime.combine(day, cal.close_time(day), NY) + SETTLE
    if now < settled:
        raise DataNotReady(f"Closing data for {day} is fetched only after {settled:%H:%M} New York time (now {now:%m-%d %H:%M})")

    txn = store.begin(note=f"Daily update {day}")
    recorder = Recorder()
    own = fmp is None
    fmp = fmp or FmpClient(settings.fmp_api_key, settings.fmp_rate, int(settings.fmp_budget_gb * 1024 ** 3),
                           usage_path=store.root / "raw" / "fmp" / "_usage.json")
    fmp.set_recorder(recorder)
    if french_get is None and own:
        french_get = french.download
    ctx = Context(store=store, txn=txn, fmp=fmp, day=day, log=log)
    try:
        before = set(ctx.read("securities", ["sid"])["sid"])
        listed = securities.run(ctx, prev_day=done) if discover else None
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
        log(f"Prices: {len(symbols):,} securities, {first} to {day}, {len(px):,} rows; {len(failed)} could not be fetched")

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
            splits, dividends = _stack(splits, s2), _stack(dividends, d2)
        splits = splits.drop_duplicates(["sid", "date"])
        if len(splits):
            have = store.read("splits", ["sid", "date", "ratio"])
            near = store.read("prices_daily", ["sid", "date", "close"],
                              "date >= ? and sid in (select unnest(?::integer[]))",
                              [splits["date"].min() - timedelta(days=30), sorted(int(x) for x in splits["sid"].unique())])
            closes = pd.concat([near, px[["sid", "date", "close"]]]).drop_duplicates(["sid", "date"], keep="last")
            sessions = cal.sessions_between(splits["date"].min().date() - timedelta(days=30), day)
            splits, notes = settle_splits(splits, have, closes, sessions)
            for n in notes:
                ctx.issue(n.pop("kind"), n.pop("sid"), **n)
                log(f"Splits: {ctx.issues[-1]}")
        ctx.write("splits", splits)
        ctx.write("dividends", dividends.drop_duplicates(["sid", "ex_date"]))

        # 市值：和价格一样，对全部在跟踪的证券重取最近几个交易日到今天（历史市值接口，和装载用的是同一个）。
        # 不用 market-capitalization-batch：它和即时报价一样，有 14% 的证券和历史接口对不上
        # （加拿大的银行用加元、BRK-B 只算 B 股、TSLA 多了两成），2026-11-18 全市场核对时发现的。
        old_symbols = {s: sid for s, sid in symbols.items() if sid not in new_sids}
        caps = prices.fetch_cap_history(fmp, old_symbols, first, day)
        if new_symbols:
            caps = _stack(caps, prices.fetch_cap_history(fmp, new_symbols, day - timedelta(days=NEW_HISTORY_DAYS), day))
        caps = caps.drop_duplicates(["sid", "date"], keep="last")
        ctx.write("market_cap", prices.cap_rows(caps, px, ctx.read("splits"), _last_shares(store, first)))

        # 财报
        etfs = set(sec.loc[sec["security_type"] == "etf", "sid"])
        companies = {s: sid for s, sid in symbols.items() if sid not in etfs}
        new_companies = {s: sid for s, sid in new_symbols.items() if sid not in etfs}
        calendar_raw = earnings.fetch_calendar(fmp, done - timedelta(days=10), day)
        recent = (done - timedelta(days=3)).isoformat()
        announced = {x.get("symbol") for x in calendar_raw if x.get("epsActual") is not None and str(x.get("date")) >= recent}
        todo = _statements_due(ctx, companies, new_sids, done, announced)
        if todo:
            fresh, failed_statements = statements.fetch(fmp, todo)
            annual, failed_annual = statements.fetch(fmp, todo, "A", ANNUAL_LIMIT)
            fresh = _stack(fresh, annual)
            existing = ctx.read("statements", where="sid in (select unnest(?::integer[]))", params=[list(todo.values())])
            ctx.write("statements", statements.merge_versions(existing, fresh, day))
            log(f"Statements: checked {len(todo):,} securities, wrote {ctx.rows.get('statements', 0):,} rows; "
                f"{len(set(failed_statements) | set(failed_annual))} could not be fetched")

        # 汇率：报表里出现过的币种，和价格一样重取最近几个交易日；新出现的币种取全部历史
        _fx(ctx, first)

        # 财报公告、评级变动、一致预期、行业
        _events(ctx, companies, new_companies, calendar_raw, done)
        _sectors(ctx, companies, sec, new_sids)

        # 退市
        if listed is not None:
            _delistings(ctx, symbols, listed)

        # Fama-French 因子
        if french_get is not None:
            _french(ctx, french_get, done)

        # 检查，提交
        adjust = _adjust_check(ctx, txn.preview(), symbols, day)
        # 检查，提交
        checks = run_checks(txn.preview(), day, failed=len(failed), tracked=len(symbols), restated=restated,
                            reviews=reviews, adjust=adjust)
        if blocking_failures(checks):
            raise DataCheckFailed(checks, ctx.issues)
        recorder.flush(txn)
        version = txn.commit()
    except BaseException:
        txn.abort()
        raise
    finally:
        if own:
            fmp.close()
    return UpdateReport(day, version, dict(ctx.rows), checks, fmp.calls, fmp.bytes, list(ctx.issues))


def settle_splits(splits: pd.DataFrame, have: pd.DataFrame, closes: pd.DataFrame,
                  sessions: list[date]) -> tuple[pd.DataFrame, list[dict]]:
    """这次取到的拆股 -> (要写的拆股, 要记的问题)。纯函数。

    FMP 有时先把拆股记在公告日或预计日，实际生效晚一两天（2026-11-19 的 SOS：记着当天 20 合 1，价格没跳）。
    照写的话，复权会把以前的价格全错一个比例，阻断级检查 splits.consistent 也会把整个更新挡住。所以：
    - 库里已经有的（同一天，或者同一比例、前后 REDATE_SESSIONS 个交易日内，即以前改过日子的）：照库里的，不再写。
    - 价格在 FMP 给的那天按比例跳了：照写。
    - 没跳：在前后 REDATE_SESSIONS 个交易日里找按比例跳了的那天，找到了按那天写，记 split_redated；
      找不到、FMP 给的日子又在最近 PENDING_SESSIONS 个交易日里：先不写，记 split_pending（以后每天重取时再看）；
      找不到、日子更早：照写，让阻断级检查拦下来，人来看。
    splits：sid、date、ratio、known_date。have：库里的拆股（sid、date、ratio）。
    closes：这些证券的原始收盘价（sid、date、close），要盖住拆股日前后。sessions：交易日（升序），到今天为止。"""
    from quantlab.data.quality import SPLIT_RANGE
    pos = {pd.Timestamp(d): i for i, d in enumerate(sessions)}
    recent = {pd.Timestamp(d) for d in sessions[-PENDING_SESSIONS:]}
    have = have.assign(date=pd.to_datetime(have["date"]))
    by_sid = {sid: g.set_index("date")["close"].sort_index() for sid, g in closes.groupby("sid")}
    keep, notes = [], []
    for r in splits.itertuples(index=False):
        when = pd.Timestamp(r.date)
        mine = have[have["sid"] == r.sid]
        if (mine["date"] == when).any():
            continue
        i = pos.get(when)
        if i is not None and any(abs(x.ratio / r.ratio - 1) < 1e-6 and x.date in pos and abs(pos[x.date] - i) <= REDATE_SESSIONS
                                 for x in mine.itertuples(index=False)):
            continue
        c = by_sid.get(r.sid)
        if i is None or _jumps(c, when, r.ratio, SPLIT_RANGE):
            keep.append(r._asdict())
            continue
        lo, hi = max(0, i - REDATE_SESSIONS), min(len(sessions) - 1, i + REDATE_SESSIONS)
        hits = [pd.Timestamp(sessions[k]) for k in range(lo, hi + 1) if _jumps(c, pd.Timestamp(sessions[k]), r.ratio, SPLIT_RANGE)]
        if hits:
            d = min(hits, key=lambda x: abs(pos[x] - i))
            keep.append({**r._asdict(), "date": d, "known_date": d})
            notes.append({"kind": "split_redated", "sid": int(r.sid), "fmp_date": str(when.date()), "date": str(d.date()),
                          "ratio": float(r.ratio)})
        elif when in recent:
            notes.append({"kind": "split_pending", "sid": int(r.sid), "fmp_date": str(when.date()), "ratio": float(r.ratio)})
        else:
            keep.append(r._asdict())
    out = pd.DataFrame(keep, columns=splits.columns)
    return out.drop_duplicates(["sid", "date"]).reset_index(drop=True), notes


def _jumps(closes: pd.Series | None, d: pd.Timestamp, ratio: float, ok: tuple[float, float]) -> bool:
    """这一天的原始收盘价 × ratio ÷ 前一个有价格的日子的收盘价，在 ok 范围里没有。"""
    if closes is None or d not in closes.index:
        return False
    prev = closes[closes.index < d]
    return not prev.empty and ok[0] <= closes[d] * ratio / prev.iloc[-1] <= ok[1]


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
        raise QuantLabError("The data store has no SPY (the benchmark ETF should be created by the first load)")
    by_day = px.groupby("date")["sid"].nunique()
    today, prev = int(by_day.get(pd.Timestamp(day), 0)), int(by_day.get(pd.Timestamp(done), 0))
    has_spy = ((px["sid"] == symbols["SPY"]) & (px["date"] == pd.Timestamp(day))).any()
    if not has_spy or today < MIN_COVERAGE * prev:
        raise DataNotReady(f"FMP does not have closing data for {day} yet (SPY {'has it' if has_spy else 'missing'}; "
                           f"{today:,} securities with prices, {prev:,} on the previous trading day)")


def _last_shares(store: Store, done: date) -> pd.DataFrame:
    """每只证券到 done 为止最后一次已知的股本：列 sid、date、shares。只往回找 30 天。"""
    return store.sql("""
        select sid, date, shares from (
            select sid, date, shares, row_number() over (partition by sid order by date desc) as rn
            from market_cap where date <= ? and date >= ?::date - 30 and shares is not null
        ) where rn = 1""", [done, done])


def _statements_due(ctx: Context, companies: dict[str, int], new_sids: set, done: date, announced: set[str]) -> dict[str, int]:
    """今天要查哪些证券的财报：最近有公告的、逾期没报的（轮着查）、轮到复查的、新出现的。基准 ETF 不查。"""
    turn = _turn(ctx.day)
    have = ctx.read("statements", ["sid", "freq", "period_end"])
    late = set(statements.overdue(have, list(companies.values()), ctx.day))
    due = {}
    for symbol, sid in companies.items():
        if (symbol in announced or sid in new_sids or sid % RECHECK_GROUPS == turn % RECHECK_GROUPS
                or (sid in late and sid % OVERDUE_GROUPS == turn % OVERDUE_GROUPS)):
            due[symbol] = sid
    return due


def _stack(*frames: pd.DataFrame) -> pd.DataFrame:
    """拼几张同样列的表，空的不算（pandas 拼空表会改列的类型）。"""
    full = [f for f in frames if len(f)]
    return pd.concat(full, ignore_index=True) if full else frames[0]


def _turn(day: date) -> int:
    """一个随交易日递增的序号，轮着取的几样东西都按它分组。"""
    return len(cal.sessions_between(date(2020, 1, 1), day))


def _fx(ctx: Context, first: date) -> None:
    """报表里出现过的币种（不含美元）：已有汇率的重取 first..今天；没有的从 FX_START 起取全部。"""
    used = fx.used_currencies(ctx.read("statements", ["currency"]))
    if not used:
        return
    have = set(ctx.read("fx_daily", ["currency"])["currency"])
    old, new = [c for c in used if c in have], [c for c in used if c not in have]
    rows, failed = fx.fetch(ctx.fmp, old, first, ctx.day) if old else (pd.DataFrame(columns=fx.COLUMNS), [])
    if new:
        more, failed_new = fx.fetch(ctx.fmp, new, fx.FX_START, ctx.day)
        rows, failed = _stack(rows, more), failed + failed_new
    ctx.write("fx_daily", rows)
    for c in failed:
        ctx.issue("fx_missing", None, currency=c)
    ctx.log(f"FX: {len(used)} currencies, wrote {len(rows):,} rows" + (f"; new currencies {', '.join(new)}" if new else "")
            + (f"; could not fetch {', '.join(failed)}" if failed else ""))


def _french(ctx: Context, get, done: date) -> None:
    """每周第一个交易日（或表还没有时）取一次 Fama-French。网站出错、格式变了：记问题 ff_fetch_failed，不拦每日更新。"""
    if not french.due(ctx.day, done, ctx.txn.preview().has("ff_factors")):
        return
    try:
        french.ingest(ctx, get)
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as e:
        ctx.issue("ff_fetch_failed", None, error=f"{type(e).__name__}: {e}")
        ctx.log(f"Fama-French: could not fetch ({type(e).__name__}: {e}), skipped this time")


def _events(ctx: Context, companies: dict[str, int], new_companies: dict[str, int], calendar_raw: list[dict],
            done: date) -> None:
    """财报公告（日历一次调用）、评级变动（最新新闻翻几页）、一致预期（轮着取 1/10）。新证券补上公告和评级的历史。"""
    fmp, day = ctx.fmp, ctx.day
    earn = earnings.calendar_rows(calendar_raw, companies)
    rates = ratings.fetch_latest(fmp, companies, done - timedelta(days=3))
    if new_companies:
        h, _ = earnings.fetch_history(fmp, new_companies)
        r, _ = ratings.fetch_history(fmp, new_companies)
        earn, rates = _stack(earn, h), _stack(rates, r)
    ctx.write("earnings", earn.drop_duplicates(["sid", "announce_date"], keep="last"))
    ctx.write("ratings", rates.drop_duplicates(["sid", "date", "firm"], keep="last"))
    due = set(estimates.due(sorted(companies.values()), _turn(day))) | set(new_companies.values())
    est, failed = estimates.fetch(fmp, {s: sid for s, sid in companies.items() if sid in due}, day)
    ctx.write("estimates", est)
    ctx.log(f"Earnings {len(earn):,} rows, analyst ratings {len(rates):,} rows, estimates {len(est):,} rows for {len(due):,} securities"
            + (f" ({len(failed)} could not be fetched)" if failed else ""))


def _sectors(ctx: Context, companies: dict[str, int], sec: pd.DataFrame, new_sids: set) -> None:
    """行业：轮着查 1/20 的证券的 profile，加上新证券，变了的才写。"""
    known = ctx.profiles if ctx.profiles is not None else pd.DataFrame(columns=[*securities.PROFILE_COLUMNS, "sid"])
    known = known[known["sid"].isin(new_sids)]                     # 新证券的 profile 对名单时已经取过了
    due = set(sectors.due(sorted(companies.values()), _turn(ctx.day))) - set(known["sid"])
    todo = {s: sid for s, sid in companies.items() if sid in due}
    p = securities.fetch_profiles(ctx.fmp, list(todo)) if todo else known.iloc[:0]
    p = pd.concat([f for f in (p.assign(sid=p["symbol"].map(todo)), known) if len(f)] or [known], ignore_index=True)
    if p.empty:
        return
    existing = ctx.read("sectors", where="sid in (select unnest(?::integer[]))", params=[list(todo.values())])
    first = pd.to_datetime(sec.set_index("sid")["first_date"])
    ctx.write("sectors", sectors.sector_rows(p, existing, first, ctx.day))


def _delistings(ctx: Context, symbols: dict[str, int], listed: set[str]) -> None:
    """价格断了 5 个交易日、今天的名单里也没有了的：写 last_date 和 delistings。只是价格断了的记一个问题。"""
    day = ctx.day
    sessions = cal.sessions_between(day - timedelta(days=30), day)
    last = ctx.read("prices_daily", ["sid", "date"], "date >= ?", [day - timedelta(days=60)]).groupby("sid")["date"].max()
    last = last[last.index.isin(list(symbols.values()))]
    gone = delistings.stale(last, sessions)
    if not gone:
        return
    symbol_of = {sid: s for s, sid in symbols.items()}
    still = [sid for sid in gone if symbol_of[sid] in listed]
    for sid in still:
        ctx.issue("price_gap", sid, symbol=symbol_of[sid], last_price=str(last[sid].date()))
    dead = [sid for sid in gone if symbol_of[sid] not in listed]
    if not dead:
        return
    px = ctx.read("prices_daily", ["sid", "date", "close"], "sid in (select unnest(?::integer[])) and date >= ?",
                  [dead, day - timedelta(days=270)])
    rows = delistings.delisting_rows(dead, px)
    sec = ctx.read("securities", where="sid in (select unnest(?::integer[]))", params=[dead])
    sec = sec.merge(rows[["sid", "last_date"]].rename(columns={"last_date": "_last"}), on="sid")
    ctx.write("securities", sec.assign(last_date=sec.pop("_last")))
    ctx.write("delistings", rows)
    for r in rows.itertuples(index=False):
        ctx.issue("delisted", int(r.sid), symbol=symbol_of[r.sid], last_date=str(r.last_date.date()), how=r.kind)
    ctx.log(f"Delistings: {len(rows)} ({', '.join(symbol_of[s] for s in rows['sid'][:8])})")


def _adjust_check(ctx: Context, staged: Store, symbols: dict[str, int], day: date) -> CheckResult | None:
    """抽 ADJUST_SAMPLE 只证券，自己推的全复权日收益（DataPortal）和 FMP 分红复权价的日收益比。"""
    sids = sorted(symbols.values())
    if not sids:
        return None
    start = _turn(day) * 7919 % len(sids)                        # 每天换一批，结果是确定的
    sample = [sids[(start + i * max(1, len(sids) // ADJUST_SAMPLE)) % len(sids)] for i in range(min(ADJUST_SAMPLE, len(sids)))]
    sample = sorted(set(sample))
    symbol_of = {sid: s for s, sid in symbols.items()}
    first = cal.sessions_between(day - timedelta(days=45), day)[-21:][0]
    params = [{"symbol": symbol_of[sid], "from": first.isoformat(), "to": day.isoformat()} for sid in sample]
    frames = []
    for p, got in ctx.fmp.get_many("historical-price-eod/dividend-adjusted", params):
        if got:
            d = pd.DataFrame(got)
            if "adjClose" in d and "date" in d:
                d = pd.DataFrame({"sid": symbols[p["symbol"]], "date": pd.to_datetime(d["date"]),
                                  "close": pd.to_numeric(d["adjClose"], errors="coerce")}).sort_values("date")
                frames.append(d.assign(ret=d["close"].pct_change()))
    if not frames:
        return None
    theirs = pd.concat(frames, ignore_index=True)[["sid", "date", "ret"]]
    own = DataPortal(staged).prices(sample, ("close",), first=first, last=day, adjust="total").reset_index()
    own = own.sort_values(["sid", "date"])
    own["ret"] = own.groupby("sid")["close"].pct_change()
    return compare_adjusted(own[["sid", "date", "ret"]], theirs, len(sample))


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
