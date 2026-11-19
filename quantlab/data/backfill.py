"""历史回填和旧缓存的导入（B 阶段）。

回填：把首次装载（最近 3 年）之前的历史补到 2006 年（或 FMP 有的最早一年）。
- 和每日更新、首次装载用同一套接入器，只是日期范围不同。
- 只写比已有数据**更早**的东西：价格、市值、拆股、分红只写"装载起点"（calendar 的第一天）以前的日子；
  报表、公告、评级只加还没有的（报告期、公告日、评级日），已有的一行都不动。所以不会碰到每日更新写的部分。
- 按证券分批（默认 200 只），每批一个事务、一次提交。进度记在 <数据目录>/raw/_backfill.json：每张表做完了哪些证券。
  中断了重跑，接着没做完的做。
- 一次运行的流量有上限（daily_budget_gb），到了就停，下次再跑。

导入旧缓存：legends/quant-lab/data/fmp_cache 是旧框架 2026 年 9–10 月取的 FMP 原始响应（每次调用一个 JSON）。
报表（季度、年度）、财报公告、评级、拆股、公司资料（行业）可以直接喂给对应接入器的"转"那一半，和从 FMP 取到的走同一条路，
省下大量调用。旧缓存里的价格是分红复权的，不导入；市值要配原始价才能用，也不导入（回填时重取）。
导入的报表都按版本 1 处理（旧缓存的抓取日期是 2026 年 9–10 月，比装载的还早，看不到之后的重述）。
"""
import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path

import pandas as pd

from quantlab.contracts.errors import QuantLabError
from quantlab.core.settings import Settings
from quantlab.data import calendar as cal
from quantlab.data.fmp import FmpClient, chunks
from quantlab.data.ingest import Context, earnings, fx, prices, ratings, sectors, securities, statements
from quantlab.data.store import Store
from quantlab.data.update import Recorder, tracked_symbols

TABLES = ("prices", "actions", "caps", "statements", "annual", "earnings", "ratings", "sectors", "fx")
QUARTERS = 100                   # 季度报表一次要多少期：25 年
YEARS = 25


@dataclass
class BackfillReport:
    version: str
    done: dict[str, int] = field(default_factory=dict)        # 每张表这次做完了多少只证券
    rows: dict[str, int] = field(default_factory=dict)        # 每张表这次写了多少行
    left: dict[str, int] = field(default_factory=dict)        # 每张表还剩多少只证券没做
    stopped: str = ""                                         # 为什么停了（流量到了上限）；做完了是空的
    failed: list[str] = field(default_factory=list)


def backfill(root, settings: Settings, first: date, tables: tuple[str, ...] = TABLES, *, fmp: FmpClient | None = None,
             batch: int = 200, budget_gb: float | None = None, only: list[str] | None = None, log=print) -> BackfillReport:
    """把 first 以来、装载起点以前的历史补进数据仓库。返回报告；没做完（流量到了上限）时 stopped 写着原因，重跑接着做。
    tables：要补哪几样（TABLES 的子集）。only：只补这些代码（试跑用）。"""
    bad = set(tables) - set(TABLES)
    if bad:
        raise QuantLabError(f"不认识的表：{sorted(bad)}；可以选 {', '.join(TABLES)}")
    store = Store(root)
    start = store.info("calendar")["min_date"]
    if start is None:
        raise QuantLabError("数据仓库是空的。先做首次装载：ql data load")
    progress = _BackfillProgress(store.root / "raw" / "_backfill.json", first, date.fromisoformat(start))
    cutoff = progress.cutoff                                 # 装载的起点：比它早的才归回填管。第一次回填时定下来
    if first >= cutoff:
        raise QuantLabError(f"回填的起点 {first} 不早于已有数据的第一天 {cutoff}，没有要补的")
    symbols = tracked_symbols(store.read("securities"), store.read("symbols"))
    if only is not None:
        symbols = {s: sid for s, sid in symbols.items() if s in set(only) or s == "SPY"}
    own = fmp is None
    fmp = fmp or FmpClient(settings.fmp_api_key, settings.fmp_rate, int(settings.fmp_budget_gb * 1024 ** 3),
                           usage_path=store.root / "raw" / "fmp" / "_usage.json")
    budget = None if budget_gb is None else budget_gb * 1e9
    report = BackfillReport(store.version)
    try:
        order = sorted(symbols, key=lambda s: (s != "SPY", symbols[s]))     # SPY 最先：交易日历靠它
        for table in tables:
            if table == "fx":                                # 汇率按货币做，不按证券
                store = _backfill_fx(store, fmp, first, progress, report, log)
                continue
            todo = [s for s in order if symbols[s] not in progress.done(table)]
            log(f"回填 {table}：{first} 到 {cutoff - timedelta(days=1)}，{len(todo):,} 只证券要做")
            for part in chunks(todo, batch):
                if budget is not None and fmp.bytes >= budget:
                    report.stopped = f"这次的流量已经用了 {fmp.bytes / 1e9:.2f} GB，到了上限 {budget_gb} GB"
                    break
                store, rows, failed = _batch(store, fmp, table, {s: symbols[s] for s in part}, first, cutoff, log)
                progress.add(table, [symbols[s] for s in part if s not in failed])
                report.done[table] = report.done.get(table, 0) + len(part) - len(failed)
                report.rows[table] = report.rows.get(table, 0) + rows
                report.failed += failed
                log(f"  {table}：{len(part)} 只，写了 {rows:,} 行，累计 {fmp.calls:,} 次调用、{fmp.bytes / 1e6:,.0f} MB"
                    + (f"；取不到 {len(failed)} 只" if failed else ""))
            if report.stopped:
                break
        if "prices" in tables:
            store = _extend_calendar(store, first, cutoff)
    finally:
        if own:
            fmp.close()
    report.version = store.version
    report.left = {t: len([s for s in symbols if symbols[s] not in progress.done(t)]) for t in tables if t != "fx"}
    if "fx" in tables:
        report.left["fx"] = len(set(fx.used_currencies(store.read("statements", ["currency"]))) - progress.done("fx"))
    return report


def _batch(store: Store, fmp: FmpClient, table: str, symbols: dict[str, int], first: date, cutoff: date,
           log) -> tuple[Store, int, list[str]]:
    """补一批证券的一样东西，提交。返回 (新版本的 Store, 写了几行, 取不到的代码)。"""
    txn = store.begin(f"回填 {table}：{len(symbols)} 只证券，{first} 起")
    recorder = Recorder()
    fmp.set_recorder(recorder)
    ctx = Context(store=store, txn=txn, fmp=fmp, day=cutoff, log=log)
    last = cutoff - timedelta(days=1)
    sec = ctx.read("securities")
    etfs = set(sec.loc[sec["security_type"] == "etf", "sid"])
    companies = {s: sid for s, sid in symbols.items() if sid not in etfs}
    failed: list[str] = []
    try:
        if table == "prices":
            px, failed = prices.fetch_prices(fmp, symbols, first, last)
            ctx.write("prices_daily", _before(px, "date", cutoff))
            if len(px):
                first_price = px.groupby("sid")["date"].min()
                sec_fix, sym_fix = securities.set_first_dates(sec, ctx.read("symbols"), first_price)
                ctx.write("securities", sec_fix)
                txn.write("symbols", sym_fix)
                _move_first_sector(ctx, sec, sec_fix)
        elif table == "actions":
            splits, dividends = prices.fetch_actions(fmp, symbols, first, last)
            ctx.write("splits", _new_keys(ctx, "splits", _before(splits, "date", cutoff)))
            ctx.write("dividends", _new_keys(ctx, "dividends", _before(dividends, "ex_date", cutoff)))
        elif table == "caps":
            caps = prices.fetch_cap_history(fmp, symbols, first, last)
            px = ctx.read("prices_daily", ["sid", "date", "close"], "date < ? and sid in (select unnest(?::integer[]))",
                          [cutoff, list(symbols.values())])
            splits = ctx.read("splits", ["sid", "date", "ratio"])
            no_seed = pd.DataFrame(columns=["sid", "date", "shares"])
            ctx.write("market_cap", _before(prices.cap_rows(caps, px, splits, no_seed), "date", cutoff))
        elif table in ("statements", "annual"):
            freq, limit = ("Q", QUARTERS) if table == "statements" else ("A", YEARS)
            fresh, failed = statements.fetch(fmp, companies, freq, limit)
            ctx.write("statements", _new_periods(ctx, fresh, cutoff))
        elif table == "earnings":
            rows, failed = earnings.fetch_history(fmp, companies)
            ctx.write("earnings", _new_keys(ctx, "earnings", _known_by(ctx, rows)))
        elif table == "ratings":
            rows, failed = ratings.fetch_history(fmp, companies)
            ctx.write("ratings", _new_keys(ctx, "ratings", _known_by(ctx, rows)))
        elif table == "sectors":
            p = securities.fetch_profiles(fmp, list(companies))
            _write_sectors(ctx, p.assign(sid=p["symbol"].map(companies)), sec, cutoff)
            failed = sorted(set(companies) - set(p["symbol"]))
        recorder.flush(txn)
        version = txn.commit()
    except BaseException:
        txn.abort()
        raise
    return Store(store.root, version), sum(ctx.rows.values()), failed


def _backfill_fx(store: Store, fmp: FmpClient, first: date, progress: "_BackfillProgress", report: BackfillReport,
                 log) -> Store:
    """报表里用到的币种，first 到已有数据的最后一天的汇率。汇率表是新加的，所以不限于装载起点以前；只加还没有的行。"""
    used = fx.used_currencies(store.read("statements", ["currency"]))
    todo = [c for c in used if c not in progress.done("fx")]
    log(f"回填 fx：{len(used)} 种外币，{len(todo)} 种要做")
    if not todo:
        return store
    last = date.fromisoformat(store.info("calendar")["max_date"])
    rows, failed = fx.fetch(fmp, todo, first, last)
    if len(rows):
        have = store.read("fx_daily", ["currency", "date"])
        if len(have):
            hit = pd.MultiIndex.from_frame(rows[["currency", "date"]]).isin(pd.MultiIndex.from_frame(have))
            rows = rows[~hit]
    txn = store.begin(f"回填 fx：{len(todo)} 种外币，{first} 起")
    if len(rows):
        txn.append("fx_daily", rows)
    store = Store(store.root, txn.commit())
    progress.add("fx", [c for c in todo if c not in failed])
    report.done["fx"], report.rows["fx"] = len(todo) - len(failed), len(rows)
    report.failed += [f"汇率 {c}" for c in failed]
    log(f"  fx：写了 {len(rows):,} 行，累计 {fmp.calls:,} 次调用" + (f"；取不到 {', '.join(failed)}" if failed else ""))
    return store


def _before(df: pd.DataFrame, col: str, cutoff: date) -> pd.DataFrame:
    return df[pd.to_datetime(df[col]) < pd.Timestamp(cutoff)] if len(df) else df


def _known_by(ctx: Context, df: pd.DataFrame) -> pd.DataFrame:
    """只要已有数据的最后一天以前就可知的行：更晚的归每日更新管。"""
    last = ctx.store.info("calendar")["max_date"]
    return df[pd.to_datetime(df["known_date"]) <= pd.Timestamp(last)] if len(df) and last else df


def _move_first_sector(ctx: Context, old: pd.DataFrame, moved: pd.DataFrame) -> None:
    """证券的 first_date 往前挪了：它的第一行行业（当时按旧的 first_date 记的）跟着挪。sectors 表小，整张替换。"""
    if moved.empty:
        return
    table = ctx.read("sectors")
    was = pd.to_datetime(old.set_index("sid")["first_date"])
    now = pd.to_datetime(moved.set_index("sid")["first_date"])
    first = table.sort_values("date").drop_duplicates("sid")
    first = first[first["sid"].isin(now.index) & (first["date"] == first["sid"].map(was))]
    if first.empty:
        return
    keep = table.drop(index=first.index)
    ctx.txn.write("sectors", pd.concat([keep, first.assign(date=first["sid"].map(now), known_date=first["sid"].map(now))],
                                       ignore_index=True))


def _new_keys(ctx: Context, table: str, df: pd.DataFrame) -> pd.DataFrame:
    """只留表里还没有的主键：回填不改已有的行。"""
    if df.empty:
        return df
    from quantlab.contracts.schemas import TABLES as SPECS
    key = list(SPECS[table].key)
    have = ctx.read(table, key, "sid in (select unnest(?::integer[]))", [sorted(set(df["sid"].astype(int)))])
    if have.empty:
        return df
    df = df.copy()
    for k in key:
        if k != "sid" and SPECS[table].columns[k] == "date32":
            df[k] = pd.to_datetime(df[k])
    hit = pd.MultiIndex.from_frame(df[key]).isin(pd.MultiIndex.from_frame(have[key].astype({"sid": df["sid"].dtype})))
    return df[~hit]


def _new_periods(ctx: Context, fresh: pd.DataFrame, cutoff: date) -> pd.DataFrame:
    """报表只加还没有的报告期（版本 1），而且可知日期要在装载起点以前或者就是已有数据范围里的：已有的报告期不动。"""
    if fresh.empty:
        return fresh
    existing = ctx.read("statements", where="sid in (select unnest(?::integer[]))",
                        params=[sorted(set(fresh["sid"].astype(int)))])
    add = statements.merge_versions(existing, fresh, cutoff)
    add = add[add["version"] == 1]
    last = ctx.store.info("calendar")["max_date"]
    return add[add["known_date"] <= pd.Timestamp(last)] if last else add


def _write_sectors(ctx: Context, profiles: pd.DataFrame, sec: pd.DataFrame, day: date) -> None:
    if profiles.empty:
        return
    existing = ctx.read("sectors", where="sid in (select unnest(?::integer[]))", params=[sorted(set(profiles["sid"]))])
    first = pd.to_datetime(sec.set_index("sid")["first_date"])
    rows = sectors.sector_rows(profiles, existing, first, day)
    ctx.write("sectors", rows[~rows["sid"].isin(set(existing["sid"]))])      # 回填只补第一次看到的那行


def _extend_calendar(store: Store, first: date, cutoff: date) -> Store:
    """交易日历往前延：SPY 在 first..cutoff 之间有价格的日子。"""
    days = store.sql("select distinct p.date from prices_daily p join symbols y on y.sid = p.sid "
                     "where y.symbol_fmp = 'SPY' and p.date >= ? and p.date < ? order by 1", [first, cutoff])["date"]
    if days.empty:
        return store
    txn = store.begin(f"回填：交易日历 {days.iloc[0].date()} 到 {days.iloc[-1].date()}")
    txn.append("calendar", pd.DataFrame({"date": days, "is_half_day": [cal.is_half_day(d.date()) for d in days]}))
    return Store(store.root, txn.commit())


class _BackfillProgress:
    """回填做到哪了：{"first": 起点, "cutoff": 装载的起点, "done": {表: [sid]}}。
    cutoff 第一次回填时定下来（回填会把日历往前延，不能每次重新看日历的第一天）。起点往前改了就从头来。"""

    def __init__(self, path: Path, first: date, cutoff: date):
        self.path, self.first, self.cutoff = path, first, cutoff
        self._done: dict[str, set[int]] = {}
        if path.exists():
            saved = json.loads(path.read_text())
            self.cutoff = date.fromisoformat(saved.get("cutoff") or cutoff.isoformat())
            if saved.get("first") and date.fromisoformat(saved["first"]) <= first:
                self.first = date.fromisoformat(saved["first"])
                self._done = {t: set(v) for t, v in saved.get("done", {}).items()}

    def done(self, table: str) -> set[int]:
        return self._done.get(table, set())

    def add(self, table: str, sids: list[int]) -> None:
        self._done.setdefault(table, set()).update(sids)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({"first": self.first.isoformat(), "cutoff": self.cutoff.isoformat(),
                                         "done": {t: sorted(v) for t, v in self._done.items()}}))


# —— 导入旧缓存 ——

@dataclass
class LegacyReport:
    version: str
    files: dict[str, int] = field(default_factory=dict)      # 每个接口读了多少个文件
    rows: dict[str, int] = field(default_factory=dict)       # 每张表写了多少行
    matched: int = 0                                          # 对上了 sid 的代码数
    unmatched: int = 0                                        # 缓存里有、数据仓库里没有（或不跟踪）的代码数
    bad_files: list[str] = field(default_factory=list)       # 读不出来的文件


LEGACY = {        # 旧缓存的目录 -> 用来做什么
    "income-statement": "statements", "balance-sheet-statement": "statements", "cash-flow-statement": "statements",
    "earnings": "earnings", "grades": "ratings", "splits": "splits", "profile": "sectors",
}
_NAME = re.compile(r"(?:^|_)symbol-(?P<symbol>.+?)_[0-9a-f]{8}\.json$")
_PERIOD = re.compile(r"period-(?P<period>quarter|annual)")


def import_legacy(root, cache: Path, *, batch: int = 500, log=print,
                  read: Callable[[Path], dict] | None = None) -> LegacyReport:
    """把旧缓存里能用的部分导进数据仓库。只加还没有的行（报告期、公告日、评级日、拆股日），已有的一行都不动。"""
    cache = Path(cache)
    if not cache.is_dir():
        raise QuantLabError(f"没有这个目录：{cache}")
    read = read or (lambda p: json.loads(p.read_text()))
    store = Store(root)
    symbols = tracked_symbols(store.read("securities"), store.read("symbols"))
    files: dict[str, dict[str, list[Path]]] = {}             # 代码 -> 接口 -> 文件
    report = LegacyReport(store.version)
    seen = set()
    for endpoint in LEGACY:
        folder = cache / endpoint
        if not folder.is_dir():
            continue
        for p in folder.iterdir():
            m = _NAME.search(p.name)
            if not m:
                continue
            seen.add(m["symbol"])
            if m["symbol"] in symbols:
                files.setdefault(m["symbol"], {}).setdefault(endpoint, []).append(p)
                report.files[endpoint] = report.files.get(endpoint, 0) + 1
    report.matched, report.unmatched = len(files), len(seen - set(files))
    log(f"旧缓存：{len(seen):,} 个代码，其中 {len(files):,} 个是数据仓库里在跟踪的证券")
    cutoff = date.fromisoformat(store.info("calendar")["min_date"])
    for i, part in enumerate(chunks(sorted(files), batch), 1):
        txn = store.begin(f"导入旧缓存：第 {i} 批，{len(part)} 个代码")
        ctx = Context(store=store, txn=txn, fmp=None, day=cutoff, log=log)        # type: ignore[arg-type]
        try:
            _legacy_batch(ctx, {s: symbols[s] for s in part}, files, read, report, cutoff)
            store = Store(store.root, txn.commit())
        except BaseException:
            txn.abort()
            raise
        for t, n in ctx.rows.items():
            report.rows[t] = report.rows.get(t, 0) + n
        log(f"  第 {i} 批：{len(part)} 个代码，累计写了 {sum(report.rows.values()):,} 行")
    report.version = store.version
    return report


def _legacy_batch(ctx: Context, symbols: dict[str, int], files: dict, read, report: LegacyReport, cutoff: date) -> None:
    sec = ctx.read("securities")
    etfs = set(sec.loc[sec["security_type"] == "etf", "sid"])
    frames: dict[str, list[pd.DataFrame]] = {"statements": [], "earnings": [], "ratings": [], "splits": [], "profiles": []}
    for symbol, sid in symbols.items():
        got = {}
        for endpoint, paths in files[symbol].items():
            for p in paths:
                try:
                    body = read(p)
                except (ValueError, OSError):
                    report.bad_files.append(str(p))
                    continue
                if body.get("status", 200) != 200 or not isinstance(body.get("data"), list):
                    continue
                period = _PERIOD.search(p.name)
                got.setdefault((endpoint, period["period"] if period else None), []).extend(body["data"])
        if sid not in etfs:
            for period, freq in (("quarter", "Q"), ("annual", "A")):
                parts = [got.get((e, period), []) for e in ("income-statement", "balance-sheet-statement", "cash-flow-statement")]
                if all(parts):
                    frames["statements"].append(statements.transform(sid, freq, *parts))
            if got.get(("earnings", None)):
                frames["earnings"].append(earnings.earning_rows(sid, got[("earnings", None)]))
            if got.get(("grades", None)):
                frames["ratings"].append(ratings.rating_rows(sid, got[("grades", None)]))
        if got.get(("splits", None)):
            frames["splits"].append(prices.split_rows(sid, got[("splits", None)]))
        if got.get(("profile", None)):
            x = got[("profile", None)][0]
            frames["profiles"].append(pd.DataFrame([{"sid": sid, "sector": x.get("sector"), "industry": x.get("industry")}]))
    stack = lambda k: pd.concat([f for f in frames[k] if len(f)], ignore_index=True) if any(len(f) for f in frames[k]) else None  # noqa: E731
    if (st := stack("statements")) is not None:
        ctx.write("statements", _new_periods(ctx, st, cutoff))
    if (e := stack("earnings")) is not None:
        ctx.write("earnings", _new_keys(ctx, "earnings", _known_by(ctx, e)))
    if (r := stack("ratings")) is not None:
        ctx.write("ratings", _new_keys(ctx, "ratings", _known_by(ctx, r)))
    if (s := stack("splits")) is not None:
        ctx.write("splits", _new_keys(ctx, "splits", _before(s, "date", cutoff)))
    if (p := stack("profiles")) is not None:
        _write_sectors(ctx, p, sec, cutoff)
