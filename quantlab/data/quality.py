"""数据检查、可疑值和人工复核。

检查：每项是一个小函数，返回一个 CheckResult。级别 block（阻断）= 不通过就不提交这次更新、当天不发评级；
warn（提醒）= 照常提交，在界面上标出来。detail 用中文写，带关键数字。
每日更新在提交之前对"假如提交了会是什么样"的数据跑这些检查（Txn.preview()）。

可疑值（规则从旧 qf/data/caps.py、spikes.py 搬来，只负责**找出来**，不自动改；Allen 10/26 的决定）：
- 可疑市值：市值超过"报表股本 × 收盘价"的 3 倍、而且换手率低于 1%；或者市值比前一天跳了 1.5 倍以上、价格却没跳。
- 可疑价格：一天涨跌超过 50%，之后 10 个交易日以内又回到跳之前的 20% 以内；跳出去的那几天都算（一段）。
  2026-11-26 从"第二天就回来"放宽：真实数据里 USDE（2024–2026）在 13 美元和 1 美元之间来回跳、常常一停好几天，
  原来的规则最近一年只找到其中第二天就回来的 17 天，现在是 71 天；QNC（2015–2016）在 0.08 美元和几千美元之间跳。
  比较用拆股调整过的价格，拆股本身不算跳。
两种都只看市值 $10 亿以上的。人判过的（不论真假）不再列出；判为"错"的值，带着 reviews 构造的 DataPortal 读的时候剔除。
**注意（2026-11-26）：现在还没有任何地方带着 reviews 构造 DataPortal**，因子、评级、引擎读到的仍是原值；判决只让复核页不再列出。
拆股（kind = split，day 是拆股日）：价格没按比例跳变的拆股会拦住整个更新；人看过、判过（不论真假）就放行，数据本身不改。

判决存在数据库的 data_reviews 表（sql/030）。DbReviews 是给 DataPortal 用的数据库实现，MemoryReviews 是内存实现。
"""
import hashlib
import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from typing import Literal, Protocol

import numpy as np
import pandas as pd

from quantlab.contracts.schemas import TABLES
from quantlab.core import NY
from quantlab.data import calendar as cal
from quantlab.data.store import Store

MIN_COVERAGE = 0.90            # 今天有价格的证券数不低于前一个交易日的这个比例
MAX_FETCH_FAILURES = 0.02      # 取不到的证券最多占这个比例
MIN_CAP_COVERAGE = 0.95        # 有价格的证券里至少这个比例有市值
SPLIT_RANGE = (0.5, 2.0)       # 拆股日：原始收盘价 × ratio ÷ 前一天收盘价 应该落在这个范围里

LARGE = 1e9                    # 可疑值只看市值 $10 亿以上的
SHARES_X = 3.0                 # 市值超过"报表股本 × 收盘价"的这么多倍……
SHARES_TURNOVER = 0.01         # ……而且最近 20 天日均成交额不到市值的 1%
JUMP_X = 1.5                   # 市值比前一天跳的倍数，比价格的变化多出这么多
SPIKE = 0.5                    # 一天涨跌超过 50%……
COME_BACK = 0.2                # ……之后回到跳之前收盘的 20% 以内……
COME_BACK_SESSIONS = 10        # ……最多等这么多个交易日
SUSPECT_SESSIONS = 10          # 每日检查只看最近这么多个交易日的可疑值
REVIEW_DAYS = 365              # 后台复核页看最近这么多天的可疑值（流水线算好存进 data_flags）
FLAG_TABLES = ("prices_daily", "market_cap", "splits", "statements")    # 可疑值只取决于这几张表
FLAG_COLUMNS = ["sid", "date", "rn", "value", "reason", "_size"]         # suspects 要用的 flags 的列
ADJUST_TOLERANCE = 0.005       # 自己推的全复权日收益和 FMP 的差超过 0.5% 算对不上
ADJUST_MAX_BAD = 0.02          # 对不上的证券最多占抽样的这个比例
FRESH_MIN = 0.9                # 前几天公告了的公司，至少这个比例已经有了那一期的报表
FX_STALE_SESSIONS = 5          # 用到的币种，最近这么多个交易日里要有汇率
FX_JUMP = 0.15                 # 汇率一天变动超过 15% 要人看

Kind = Literal["cap", "price"]                     # 可疑值的种类
ReviewKind = Literal["cap", "price", "split"]       # 判决的种类：可疑值，加上对不上的拆股


@dataclass(frozen=True)
class CheckResult:
    """items：卡住的具体东西（每条一个能写成 JSON 的 dict），后台照着列出来让人判；
    放进 data_checks.items（sql/032）。只有能逐条判的检查才给，现在是 splits.consistent。"""
    name: str
    level: Literal["block", "warn"]
    ok: bool
    detail: str
    items: tuple[dict, ...] = ()


def run_checks(store: Store, day: date, failed: int = 0, tracked: int = 0, restated: int = 0, *,
               reviews: "Reviews | None" = None, adjust: CheckResult | None = None,
               open_issues: int | None = None) -> list[CheckResult]:
    """对 store 跑全部检查。day：数据应该更新到的交易日。
    failed / tracked / restated：这次更新里取不到的证券数、该取的证券数、重取时发现被 FMP 改过的行数
    （只有更新过程知道；单独跑检查时不传，对应的检查按 0 算）。
    reviews：人工复核的判决，可疑值的数量只算没判过的；不给就当一个都没判过。
    adjust：复权核对的结果（要调 FMP，由更新过程算好传进来，见 compare_adjusted）；不给就不出这一项。
    open_issues：data_issues 里没处理的数量（在数据库里，由调用方查好传进来）；不给就不出这一项。"""
    checks = [
        _calendar(store, day),
        _has_day(store, day),
        _coverage(store, day),
        _fetch_failures(failed, tracked),
        _keys_unique(store),
        _known_dates(store),
        _splits(store, day, reviews),
        _caps(store, day),
        _rows_jump(store),
        CheckResult("prices.restated", "warn", restated == 0,
                    f"{restated} closing prices from the last few days were changed by FMP on refetch" if restated else "No prices changed on refetch of the last few days"),
        _statements_fresh(store, day),
        _fx_coverage(store, day),
        _fx_jumps(store, day),
        _suspect_count(store, day, "cap", reviews),
        _suspect_count(store, day, "price", reviews),
    ]
    if store.has("ff_factors"):
        checks.append(_ff_fresh(store, day))
    if adjust is not None:
        checks.append(adjust)
    if open_issues is not None:
        checks.append(CheckResult("issues.open", "warn", open_issues == 0,
                                  f"{open_issues:,} open issues in the review queue" if open_issues else "Review queue is empty"))
    return checks


def blocking_failures(checks: list[CheckResult]) -> list[CheckResult]:
    return [c for c in checks if c.level == "block" and not c.ok]


# —— 阻断级 ——

def _calendar(store: Store, day: date) -> CheckResult:
    """数据里的交易日和纽交所的日历一致。不一致：要么 FMP 漏了一天，要么日历库该更新了。"""
    have = [d.date() for d in store.read("calendar", ["date"], "true order by date")["date"]]
    if not have:
        return CheckResult("calendar.matches_exchange", "block", False, "calendar table is empty")
    have = [d for d in have if d <= day]                    # 只核对到 day 为止；数据比 day 新不算错
    if not have:
        return CheckResult("calendar.matches_exchange", "block", False, f"calendar table has no days on or before {day}")
    want = cal.sessions_between(have[0], day)
    missing, extra = sorted(set(want) - set(have)), sorted(set(have) - set(want))
    ok = not missing and not extra
    detail = (f"{have[0]} to {day}: all {len(want):,} trading days match" if ok else
              f"{len(missing)} days missing ({', '.join(map(str, missing[:5]))}), {len(extra)} extra ({', '.join(map(str, extra[:5]))})")
    return CheckResult("calendar.matches_exchange", "block", ok, detail)


def _has_day(store: Store, day: date) -> CheckResult:
    n = store.sql("select count(*) as n from prices_daily p join symbols y on y.sid = p.sid "
                  "where p.date = ? and y.symbol_fmp = 'SPY'", [day])["n"].iloc[0]
    return CheckResult("prices.has_day", "block", bool(n), f"SPY {'has' if n else 'has no'} price for {day}")


def _coverage(store: Store, day: date) -> CheckResult:
    prev = cal.prev_session(day)
    got = store.sql("select date, count(*) as n from prices_daily where date in (?, ?) group by date", [day, prev])
    n = {d.date(): int(k) for d, k in zip(got["date"], got["n"], strict=True)}
    today, before = n.get(day, 0), n.get(prev, 0)
    ok = today > 0 and (before == 0 or today >= MIN_COVERAGE * before)
    share = f" ({today / before:.1%})" if before else ""
    return CheckResult("prices.coverage", "block", ok, f"{day}: {today:,} securities with prices, {before:,} on the previous trading day{share}")


def _fetch_failures(failed: int, tracked: int) -> CheckResult:
    share = failed / tracked if tracked else 0.0
    return CheckResult("prices.fetch_failures", "block", share <= MAX_FETCH_FAILURES,
                       f"{failed:,} of {tracked:,} securities could not be fetched ({share:.1%})")


def _keys_unique(store: Store) -> CheckResult:
    """每张表的主键跨分区也不重复。一个分区里由 Txn.write 保证，这里查整张表。"""
    bad = []
    for name in store.tables():
        spec = TABLES.get(name)
        if spec is None:
            continue
        key = ", ".join(f'"{k}"' for k in spec.key)
        got = store.sql(f'select count(*) as n, count(distinct ({key})) as k from "{name}"').iloc[0]
        if int(got["n"]) != int(got["k"]):
            bad.append(f"{name} has {int(got['n']) - int(got['k']):,} duplicate rows")
    return CheckResult("keys.unique", "block", not bad,
                       "; ".join(bad) if bad else f"Primary keys are unique in all {len(store.tables())} tables")


def _known_dates(store: Store) -> CheckResult:
    """known_date 没有空值，而且都是交易日（用纽交所的日历，所以数据范围之外的日子也查得了）。"""
    bad = []
    for name in store.tables():
        spec = TABLES.get(name)
        if spec is None or "known_date" not in spec.columns:
            continue
        got = store.sql(f'select known_date, count(*) as n from "{name}" group by 1')
        nulls = int(got.loc[got["known_date"].isna(), "n"].sum())
        days = got.dropna(subset=["known_date"])
        off = days[[not cal.is_session(d.date()) for d in days["known_date"]]]
        if nulls:
            bad.append(f"{name} has {nulls:,} rows with empty known_date")
        if len(off):
            example = ", ".join(str(d.date()) for d in off["known_date"][:3])
            bad.append(f"{name} has {int(off['n'].sum()):,} rows whose known_date is not a trading day ({example})")
    return CheckResult("known.not_null", "block", not bad, "; ".join(bad) if bad else "known_date is always set and always a trading day")


def _splits(store: Store, day: date, reviews: "Reviews | None" = None) -> CheckResult:
    """最近 10 天的拆股：拆股日的原始价应该按比例跳变。对不上说明拆股记错了，或者价格其实已经复权了。
    人判过的拆股（data_reviews 里 kind = split、day = 拆股日）不再拦：FMP 自己前后不一致、又改不对的时候用
    （2026-11-24 的 SOS：拆股日从 11-19 改到 11-20，重取的原始价格也变了）。"""
    since = day - timedelta(days=10)
    rows = store.sql("""
        select s.sid, s.date, s.ratio, p.close, q.close as prev_close
        from splits s
        join prices_daily p on p.sid = s.sid and p.date = s.date
        asof join prices_daily q on q.sid = s.sid and q.date < s.date
        where s.date > ? and s.date <= ?""", [since, day])
    if rows.empty:
        return CheckResult("splits.consistent", "block", True, "No splits in the last 10 days")
    move = rows["close"] * rows["ratio"] / rows["prev_close"]
    bad = rows[(move < SPLIT_RANGE[0]) | (move > SPLIT_RANGE[1])]
    seen = _reviewed(bad, (reviews or MemoryReviews()).verdicts("split"))
    passed = f" ({int(seen.sum())} mismatches already reviewed)" if seen.any() else ""
    bad = bad[~seen]
    if bad.empty:
        return CheckResult("splits.consistent", "block", True, f"Splits in the last 10 days: {len(rows)}, all moved the price by the ratio{passed}")
    names = _current_symbols(store)
    items = tuple({"kind": "split", "sid": int(r.sid), "symbol": _plain_symbol(names.get(int(r.sid))),
                   "day": f"{r.date:%Y-%m-%d}", "ratio": float(r.ratio), "close": float(r.close),
                   "prev_close": float(r.prev_close), "move": float(r.close * r.ratio / r.prev_close)}
                  for r in bad.itertuples())
    listed = ", ".join(f"{x['symbol'] or '?'} (sid {x['sid']}) {x['day']}" for x in items[:8])
    return CheckResult("splits.consistent", "block", False,
                       f"{len(bad)} splits did not move the price by the ratio: {listed}{passed}. "
                       f"Once checked, record a verdict to release: console Data → Review → Mismatched splits, "
                       f"or ql data review --kind split --symbol <symbol> --from <split day> --verdict real|wrong --by <name>",
                       items)


def _plain_symbol(x) -> str | None:
    return None if x is None or (isinstance(x, float) and pd.isna(x)) else str(x)


def _reviewed(rows: pd.DataFrame, seen: pd.DataFrame) -> pd.Series:
    """rows 的每一行（sid、date）有没有判决。"""
    if rows.empty or seen.empty:
        return pd.Series(False, index=rows.index)
    done = pd.MultiIndex.from_frame(seen[["sid", "date"]].astype({"sid": "int64"}).assign(date=lambda d: pd.to_datetime(d["date"])))
    key = pd.MultiIndex.from_frame(rows[["sid", "date"]].astype({"sid": "int64"}).assign(date=lambda d: pd.to_datetime(d["date"])))
    return pd.Series(key.isin(done), index=rows.index)


def _caps(store: Store, day: date) -> CheckResult:
    got = store.sql("""
        select count(*) as priced, count(c.market_cap) as capped
        from prices_daily p left join market_cap c on c.sid = p.sid and c.date = p.date
        where p.date = ?""", [day]).iloc[0]
    priced, capped = int(got["priced"]), int(got["capped"])
    ok = priced > 0 and capped >= MIN_CAP_COVERAGE * priced
    share = f" ({capped / priced:.1%})" if priced else ""
    return CheckResult("caps.coverage", "block", ok, f"{day}: {capped:,} of {priced:,} priced securities have a market cap{share}")


# —— 提醒级 ——

def _rows_jump(store: Store, history: int = 20) -> CheckResult:
    """每张表这次多出来的行数（按交易日摊平），和最近几次每日更新比：变少了，或者比以前最多的一次还多两倍以上，就提醒。"""
    chain = _manifests(store, history + 1)
    if len(chain) < 2:
        return CheckResult("rows.jump", "warn", True, "No previous version to compare with")
    deltas = [_delta(a, b) for a, b in zip(chain, chain[1:], strict=False)
              if a.get("note", "").startswith(("Daily update", "每日更新")) or a is chain[0]]
    now, past = deltas[0], deltas[1:]
    if len(past) < 5:
        return CheckResult("rows.jump", "warn", True, f"Only {len(past)} earlier daily updates, not enough to compare")
    odd = []
    for table, n in sorted(now.items()):
        before = [d.get(table, 0) for d in past]
        top = max(before)
        if n < 0 or n > 3 * top + 100:
            odd.append(f"{table} {n:+,.0f} rows/day (previous max {top:,.0f})")
    return CheckResult("rows.jump", "warn", not odd,
                       "; ".join(odd) if odd else f"New rows per table are normal compared with the last {len(past)} updates")


def _manifests(store: Store, n: int) -> list[dict]:
    """从 store 的版本往回数 n 份清单（含它自己），新的在前。"""
    out, m = [store.manifest], store.manifest
    while len(out) < n and m.get("parent"):
        path = store.root / "manifests" / f"{m['parent']}.json"
        if not path.exists():
            break
        m = json.loads(path.read_text())
        out.append(m)
    return out


def _delta(new: dict, old: dict) -> dict[str, float]:
    """两份清单之间每张表多了多少行，除以多出来的交易日数（漏跑了几天一起补的，按天摊平）。"""
    rows = lambda m, t: m["tables"].get(t, {}).get("rows", 0)          # noqa: E731
    days = max(1, rows(new, "calendar") - rows(old, "calendar"))
    tables = set(new["tables"]) | set(old["tables"])
    return {t: (rows(new, t) - rows(old, t)) / days for t in tables if t != "calendar"}


def _statements_fresh(store: Store, day: date) -> CheckResult:
    """3–5 个交易日以前公告了财报的公司，现在有没有那一期的报表（报告期末在公告日前 120 天以内）。"""
    if not store.has("earnings"):
        return CheckResult("statements.fresh", "warn", True, "No earnings table yet, skipped")
    sessions = cal.sessions_between(day - timedelta(days=14), day)
    if len(sessions) < 6:
        return CheckResult("statements.fresh", "warn", True, "Not enough trading days, skipped")
    lo, hi = sessions[-6], sessions[-4]
    got = store.sql("""
        select e.sid, e.announce_date,
               exists (select 1 from statements s where s.sid = e.sid and s.freq = 'Q'
                       and s.period_end <= e.announce_date and s.period_end >= e.announce_date - 120) as have
        from earnings e join securities c on c.sid = e.sid
        where e.announce_date >= ? and e.announce_date <= ? and e.eps_actual is not null
          and c.security_type = 'common' and not c.is_adr and c.last_date is null""", [lo, hi])
    if got.empty:
        return CheckResult("statements.fresh", "warn", True, f"No companies reported earnings from {lo} to {hi}")
    share = got["have"].mean()
    missing = got.loc[~got["have"], "sid"].astype(int).tolist()
    detail = f"{int(got['have'].sum()):,} of {len(got):,} companies that reported from {lo} to {hi} already have that quarter's statement ({share:.0%})"
    if missing:
        detail += f"; missing sids: {', '.join(map(str, missing[:8]))}"
    return CheckResult("statements.fresh", "warn", share >= FRESH_MIN, detail)


def _fx_coverage(store: Store, day: date) -> CheckResult:
    """报表里用到的币种（不含美元），最近 FX_STALE_SESSIONS 个交易日里都有汇率。没有就换算不了，基本面因子会是空的。"""
    used = store.sql("select distinct upper(currency) as c from statements "
                     "where currency is not null and upper(currency) <> 'USD'")["c"].tolist()
    if not used:
        return CheckResult("fx.coverage", "warn", True, "Statements only use USD")
    cut = cal.sessions_between(day - timedelta(days=20), day)[-FX_STALE_SESSIONS]
    have = store.sql("select currency, max(date) as last from fx_daily where date <= ? group by 1", [day])
    last = dict(zip(have["currency"], have["last"], strict=True))
    stale = sorted(c for c in used if c not in last or last[c] < pd.Timestamp(cut))
    detail = (f"All {len(used)} foreign currencies used in statements have FX rates in the last {FX_STALE_SESSIONS} trading days" if not stale else
              f"{len(stale)} of {len(used)} foreign currencies used in statements have no FX rate in the last {FX_STALE_SESSIONS} trading days: "
              + ", ".join(f"{c} ({last[c].date() if c in last else 'none'})" for c in stale[:8]))
    return CheckResult("fx.coverage", "warn", not stale, detail)


FF_STALE_DAYS = 75     # French 晚 3–4 周发布；最新一个月的月末离今天超过 75 天，多半是我们没取到或者他停更了


def _ff_fresh(store: Store, day: date) -> CheckResult:
    """Fama-French 因子（研究用）：最新一个月的月末离 day 不超过 FF_STALE_DAYS 天。提醒级：它不影响评级。"""
    last = store.sql("select max(date) as d from ff_factors where freq = 'M'")["d"].iloc[0]
    if pd.isna(last):
        return CheckResult("ff.fresh", "warn", False, "ff_factors has no monthly data")
    age = (pd.Timestamp(day) - pd.Timestamp(last)).days
    return CheckResult("ff.fresh", "warn", age <= FF_STALE_DAYS,
                       f"Fama-French monthly data ends {pd.Timestamp(last).date()}, {age} days ago (warns after {FF_STALE_DAYS} days)")


def _fx_jumps(store: Store, day: date) -> CheckResult:
    """最近 SUSPECT_SESSIONS 个交易日里，汇率一天变动超过 15% 的：多半是 FMP 的错值，要人看。"""
    first = cal.sessions_between(day - timedelta(days=30), day)[-SUSPECT_SESSIONS:][0]
    x = store.sql("""
        select * from (
            select currency, date, usd_per_unit, lag(usd_per_unit) over (partition by currency order by date) as prev
            from fx_daily where date >= ?::date - 20 and date <= ?)
        where date >= ? and abs(usd_per_unit / prev - 1) > ?""", [first, day, first, FX_JUMP])
    if x.empty:
        return CheckResult("fx.jumps", "warn", True, f"No FX rate moved more than {FX_JUMP:.0%} in a day in the last {SUSPECT_SESSIONS} trading days")
    items = ", ".join(f"{r.currency} {r.date:%m-%d} ({r.usd_per_unit / r.prev - 1:+.0%})" for r in x.head(8).itertuples())
    return CheckResult("fx.jumps", "warn", False, f"{len(x)} FX rates moved more than {FX_JUMP:.0%} in a day in the last {SUSPECT_SESSIONS} trading days, please check: {items}")


def _suspect_count(store: Store, day: date, kind: Kind, reviews: "Reviews | None") -> CheckResult:
    first = cal.sessions_between(day - timedelta(days=30), day)[-SUSPECT_SESSIONS:][0]
    s = suspects(store, kind, reviews or MemoryReviews(), first=first, last=day)
    what = "market caps" if kind == "cap" else "prices"
    if s.empty:
        return CheckResult(f"{kind}s.suspects", "warn", True, f"No unreviewed suspect {what} in the last {SUSPECT_SESSIONS} trading days")
    names = ", ".join(f"{r.symbol} {r.date:%m-%d}" for r in s.head(6).itertuples())
    return CheckResult(f"{kind}s.suspects", "warn", False,
                       f"{len(s)} suspect {what} waiting for review in the last {SUSPECT_SESSIONS} trading days: {names}")


def compare_adjusted(own: pd.DataFrame, fmp: pd.DataFrame, sampled: int) -> CheckResult:
    """自己推的全复权日收益和 FMP 分红复权价的日收益比。纯函数。
    own、fmp：列 sid、date、ret（日收益）。sampled：抽了多少只证券（取不到的也算在里面）。
    一只证券只要有一天差超过 0.5% 就算对不上；对不上的超过抽样的 2% 就提醒。"""
    both = own.merge(fmp, on=["sid", "date"], suffixes=("_own", "_fmp")).dropna()
    if both.empty:
        return CheckResult("adjust.matches_fmp", "warn", True, f"Sampled {sampled} securities, no days to compare")
    diff = (both["ret_own"] - both["ret_fmp"]).abs()
    bad = sorted(both.loc[diff > ADJUST_TOLERANCE, "sid"].astype(int).unique())
    n = both["sid"].nunique()
    detail = (f"Sampled {sampled}, compared {n} over {len(both):,} trading days: max daily return gap {diff.max():.4f}, "
              f"{len(bad)} securities off by more than {ADJUST_TOLERANCE:.1%}")
    if bad:
        detail += f" (sid {', '.join(map(str, bad[:8]))})"
    return CheckResult("adjust.matches_fmp", "warn", len(bad) <= ADJUST_MAX_BAD * max(n, 1), detail)


# —— 可疑值 ——

class Reviews(Protocol):
    """人工复核的判决。verdicts 返回列 sid、date、verdict（"real" / "wrong"）。"""

    def verdicts(self, kind: ReviewKind) -> pd.DataFrame: ...


@dataclass
class MemoryReviews:
    """内存里的判决。rows：列 kind、sid、date、verdict。测试和没有数据库时用。"""
    rows: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=["kind", "sid", "date", "verdict"]))

    def verdicts(self, kind: ReviewKind) -> pd.DataFrame:
        r = self.rows[self.rows["kind"] == kind]
        return pd.DataFrame({"sid": r["sid"].astype("int64"), "date": pd.to_datetime(r["date"]),
                             "verdict": r["verdict"]}).reset_index(drop=True)

    def set(self, kind: ReviewKind, sid: int, day: date, verdict: str) -> None:
        keep = ~((self.rows["kind"] == kind) & (self.rows["sid"] == sid) & (pd.to_datetime(self.rows["date"]) == pd.Timestamp(day)))
        new = pd.DataFrame([{"kind": kind, "sid": sid, "date": pd.Timestamp(day), "verdict": verdict}])
        self.rows = pd.concat([self.rows[keep], new], ignore_index=True) if keep.any() else new


class DbReviews:
    """数据库里的判决（data_reviews 表）。connect：() -> 数据库连接的上下文管理器。
    每种判决第一次用到时读一次，之后用缓存（一次运行里判决不会变）；要重新读就新建一个。"""

    def __init__(self, connect: Callable):
        self._connect = connect
        self._cache: dict[str, pd.DataFrame] = {}

    def verdicts(self, kind: ReviewKind) -> pd.DataFrame:
        if kind not in self._cache:
            with self._connect() as conn:
                rows = conn.execute("select sid, day, verdict from data_reviews where kind = %s order by sid, day",
                                    (kind,)).fetchall()
            self._cache[kind] = pd.DataFrame({"sid": pd.Series([r["sid"] for r in rows], dtype="int64"),
                                              "date": pd.to_datetime(pd.Series([r["day"] for r in rows], dtype=object)),
                                              "verdict": pd.Series([r["verdict"] for r in rows], dtype=object)})
        return self._cache[kind]


def flags(store: Store, kind: Kind, *, first: date | None = None, last: date | None = None) -> pd.DataFrame:
    """按规则找出来的可疑值，不管判没判过，一天一行。这是重的那一步：要扫这段日子的全部价格和市值，
    全部历史（2026-11 约各 2,000 万行）峰值要 5 GB 内存，所以后台只扫最近一段、按数据版本缓存它（api/internal/data.py）。
    结果只取决于数据版本和 first / last，判决由 suspects 在它之外再过滤。"""
    if kind == "cap":
        return _cap_flags(store, first, last)
    if kind == "price":
        return _price_flags(store, first, last)
    raise ValueError(f"kind must be cap or price, not {kind!r}")


def flags_key(store: Store) -> str:
    """可疑值用到的几张表（FLAG_TABLES）的文件指纹：文件没变，flags 算出来就一样。
    不用数据版本：每天写因子表也会换一个版本，可疑值却没变。"""
    parts = {t: sorted(p["sha256"] for p in store.manifest["tables"].get(t, {}).get("partitions", {}).values())
             for t in FLAG_TABLES}
    return hashlib.sha256(json.dumps(parts, sort_keys=True).encode()).hexdigest()[:32]


def review_since(store: Store) -> date | None:
    """后台复核页从哪天看起：数据更新到的那天往前 REVIEW_DAYS 天。数据目录是空的返回 None。"""
    last = store.info("calendar")["max_date"]
    return None if not last else date.fromisoformat(last) - timedelta(days=REVIEW_DAYS)


def suspects(store: Store, kind: Kind, reviews: Reviews, *, first: date | None = None,
             last: date | None = None, flagged: pd.DataFrame | None = None) -> pd.DataFrame:
    """还没有判决的可疑值：列 sid、symbol、date、value、reason，外加 last_date、days。
    连着几个交易日都可疑的算一段，只出一行：date 是这一段的第一天，last_date 是最后一天，days 是天数，
    value 是第一天的值。判过的日子不算在段里。first / last：只看这段日子（默认全部）。按市值从大到小排。
    flagged：已经算好的 flags(store, kind, first=, last=)（缓存的），给了就不再算。"""
    if kind not in ("cap", "price"):
        raise ValueError(f"kind must be cap or price, not {kind!r}")
    flagged = flags(store, kind, first=first, last=last) if flagged is None else flagged
    seen = reviews.verdicts(kind)
    if len(flagged) and len(seen):
        done = pd.MultiIndex.from_frame(seen[["sid", "date"]].assign(sid=seen["sid"].astype("int64"),
                                                                     date=pd.to_datetime(seen["date"])))
        flagged = flagged[~pd.MultiIndex.from_frame(flagged[["sid", "date"]].astype({"sid": "int64"})).isin(done)]
    cols = ["sid", "symbol", "date", "value", "reason", "last_date", "days"]
    if flagged.empty:
        return pd.DataFrame(columns=cols)
    f = flagged.sort_values(["sid", "rn"])
    f["run"] = (f["rn"] != f.groupby("sid")["rn"].shift() + 1).cumsum()
    g = f.groupby("run")
    out = g.first()
    out["last_date"], out["days"] = g["date"].max(), g.size()
    out["symbol"] = out["sid"].map(_current_symbols(store))
    return out.sort_values("_size", ascending=False)[cols].reset_index(drop=True)


def _current_symbols(store: Store) -> pd.Series:
    y = store.read("symbols", ["sid", "symbol_pub"], "end_date is null")
    return pd.Series(y["symbol_pub"].to_numpy(), index=y["sid"].astype("int64").to_numpy())


def _span(first: date | None, last: date | None, lookback: int) -> tuple[str, list]:
    """取数的日期条件：从 first 往前多取 lookback 天（算前一天、20 天均值要用）。"""
    cond, args = [], []
    if first is not None:
        cond.append("date >= ?")
        args.append(first - timedelta(days=lookback))
    if last is not None:
        cond.append("date <= ?")
        args.append(last + timedelta(days=20))       # 价格的规则要往后看 COME_BACK_SESSIONS 个交易日
    return (" and ".join(cond) or "true"), args


def _cap_flags(store: Store, first: date | None, last: date | None) -> pd.DataFrame:
    cond, args = _span(first, last, 45)
    x = store.sql(f"""
        with p as (
            select p.sid, p.date, p.close, p.volume, c.market_cap,
                   row_number() over w as rn,
                   lag(p.close) over w as prev_close, lag(c.market_cap) over w as prev_cap,
                   avg(p.close * p.volume) over (partition by p.sid order by p.date rows between 19 preceding and current row) as dollar_volume
            from (select * from prices_daily where {cond}) p
            join (select * from market_cap where {cond}) c on c.sid = p.sid and c.date = p.date
            window w as (partition by p.sid order by p.date)
        )
        select p.*, coalesce(s.ratio, 1.0) as ratio, st.shares_diluted
        from p
        left join splits s on s.sid = p.sid and s.date = p.date
        asof left join (select sid, known_date, shares_diluted from statements
                        where freq = 'Q' and shares_diluted > 0) st on st.sid = p.sid and st.known_date <= p.date
        where p.market_cap >= ?""", [*args, *args, LARGE])
    x = _within(x, first, last)
    if x.empty:
        return x.assign(value=[], reason=[])
    shares_x = x["market_cap"] / (x["shares_diluted"] * x["close"])
    turnover = x["dollar_volume"] / x["market_cap"]
    jump_x = (x["market_cap"] / x["prev_cap"]) / (x["close"] * x["ratio"] / x["prev_close"])
    by_shares = (shares_x > SHARES_X) & (turnover < SHARES_TURNOVER)
    by_jump = jump_x > JUMP_X
    hit = (by_shares | by_jump).fillna(False).astype(bool).to_numpy()
    x = x.assign(shares_x=shares_x, turnover=turnover, by_shares=by_shares, by_jump=by_jump)[hit]
    x = x.assign(value=x["market_cap"], _size=x["market_cap"])
    reasons = []
    for r in x.itertuples(index=False):
        parts = []
        if r.by_shares:
            parts.append(f"market cap ${r.market_cap / 1e9:,.1f}B is {r.shares_x:.1f}x reported shares × close, daily turnover {r.turnover:.2%}")
        if r.by_jump:
            parts.append(f"market cap moved {r.market_cap / r.prev_cap:.2f}x from the day before, price only "
                         f"{r.close * r.ratio / r.prev_close:.2f}x")
        reasons.append("; ".join(parts))
    return x.assign(reason=reasons)


def _price_flags(store: Store, first: date | None, last: date | None) -> pd.DataFrame:
    cond, args = _span(first, last, 20)
    x = store.sql(f"""
        with p as (
            select p.sid, p.date, p.close, coalesce(s.ratio, 1.0) as ratio,
                   row_number() over (partition by p.sid order by p.date) as rn
            from (select * from prices_daily where {cond} and close > 0) p
            left join splits s on s.sid = p.sid and s.date = p.date
        )
        select p.*, c.market_cap as prev_cap
        from p asof left join (select sid, date, market_cap from market_cap where {cond}) c
             on c.sid = p.sid and c.date < p.date
        order by p.sid, p.date""", [*args, *args])
    empty = x.iloc[:0].assign(value=[], reason=[], _size=[])
    if x.empty:
        return empty
    # 拆股调整：乘上到这一天为止全部拆股的比例，拆股前后的价格就能直接比
    ratio = x["ratio"].where(x["ratio"] > 0, 1.0)
    level = x["close"].to_numpy() * np.exp(np.log(ratio).groupby(x["sid"]).cumsum().to_numpy())
    sid, close, cap = x["sid"].to_numpy(), x["close"].to_numpy(), x["prev_cap"].to_numpy()
    starts = np.r_[0, np.flatnonzero(sid[1:] != sid[:-1]) + 1, len(x)]
    rows, reasons = [], []
    for a, b in zip(starts[:-1], starts[1:], strict=True):
        f = level[a:b]
        jumps = np.flatnonzero(np.abs(f[1:] / f[:-1] - 1) > SPIKE) + 1
        i_next = 0
        for i in jumps:
            if i < i_next:
                continue                                  # 还在上一段里
            base = f[i - 1]
            end = min(len(f), i + 1 + COME_BACK_SESSIONS)
            back = np.flatnonzero(np.abs(f[i + 1:end] / base - 1) <= COME_BACK)
            if not len(back) or not cap[a + i] >= LARGE:
                continue
            j = i + 1 + back[0]                           # 回来的那一天（它本身不算可疑）
            after = "next day" if j == i + 1 else f"{j - i} trading days later"
            why = (f"close {close[a + i]:,.2f}, day before {close[a + i - 1]:,.2f} ({f[i] / base - 1:+.0%}), "
                   f"{after} {close[a + j]:,.2f} (back to {f[j] / base - 1:+.0%} of the day before)")
            for k in range(i, j):
                rows.append(a + k)
                reasons.append(why)
            i_next = j
    if not rows:
        return empty
    out = x.iloc[rows].copy()
    out["_size"] = cap[[r for r in rows]]
    out = out.assign(value=out["close"], reason=reasons)
    return _within(out, first, last)


def _within(x: pd.DataFrame, first: date | None, last: date | None) -> pd.DataFrame:
    if first is not None:
        x = x[x["date"] >= pd.Timestamp(first)]
    if last is not None:
        x = x[x["date"] <= pd.Timestamp(last)]
    return x.reset_index(drop=True)


# —— 判决、检查结果、问题：写数据库 ——

def set_verdict(conn, kind: ReviewKind, sid: int, day: date, verdict: Literal["real", "wrong"], by: str,
                note: str = "") -> None:
    """记一条判决（同一天再判一次就覆盖）。conn：一个打开的数据库连接（core.db.connect）。
    kind = split 时 day 是拆股日。"""
    if kind not in ("cap", "price", "split"):
        raise ValueError(f"kind must be cap, price or split, not {kind!r}")
    if verdict not in ("real", "wrong"):
        raise ValueError(f"verdict must be real or wrong, not {verdict!r}")
    if not by:
        raise ValueError("say who made the verdict (--by)")
    conn.execute("""
        insert into data_reviews (kind, sid, day, verdict, set_by, note) values (%s, %s, %s, %s, %s, %s)
        on conflict (kind, sid, day) do update
        set verdict = excluded.verdict, set_by = excluded.set_by, note = excluded.note, set_at = now()""",
                 (kind, int(sid), day, verdict, by, note))


def set_verdict_range(conn, kind: ReviewKind, sid: int, first: date, last: date, verdict: Literal["real", "wrong"],
                      by: str, note: str = "") -> int:
    """给一段日子里的每个交易日都记同一个判决（一段连着的可疑市值常常要一起判）。返回记了几天。"""
    days = cal.sessions_between(first, last)
    for d in days:
        set_verdict(conn, kind, sid, d, verdict, by, note)
    return len(days)


def save_flags(conn, store: Store, kind: Kind, since: date | None, flagged: pd.DataFrame) -> None:
    """把算好的 flags（判决之前的）存进 data_flags，覆盖这一种原来的。"""
    f = flagged[FLAG_COLUMNS]
    rows = [{"sid": int(sid), "date": pd.Timestamp(day).date().isoformat(), "rn": int(rn),
             "value": None if pd.isna(value) else float(value), "reason": str(reason),
             "size": None if pd.isna(size) else float(size)}
            for sid, day, rn, value, reason, size in f.itertuples(index=False, name=None)]
    conn.execute("""
        insert into data_flags (kind, data_key, since, flags) values (%s, %s, %s, %s::jsonb)
        on conflict (kind) do update
        set data_key = excluded.data_key, since = excluded.since, flags = excluded.flags, computed_at = now()""",
                 (kind, flags_key(store), since, json.dumps(rows, ensure_ascii=False)))


def load_flags(conn, store: Store, kind: Kind, since: date | None) -> pd.DataFrame | None:
    """data_flags 里存着的 flags。不是这份数据（指纹对不上）、或者起点不同：返回 None，当没算过。"""
    r = conn.execute("select data_key, since, flags from data_flags where kind = %s", (kind,)).fetchone()
    if r is None or r["data_key"] != flags_key(store) or r["since"] != since:
        return None
    d = pd.DataFrame(r["flags"], columns=["sid", "date", "rn", "value", "reason", "size"])
    return pd.DataFrame({"sid": d["sid"].astype("int64"), "date": pd.to_datetime(d["date"]), "rn": d["rn"].astype("int64"),
                         "value": d["value"].astype(float), "reason": d["reason"].astype(object),
                         "_size": d["size"].astype(float)})


def precompute_flags(conn, store: Store) -> dict[str, int]:
    """每日流水线更新完数据后调：把后台复核页要看的可疑值（最近 REVIEW_DAYS 天）算好存起来。
    已经存着这份数据的就跳过。返回这次算了的种类和行数。"""
    since, done = review_since(store), {}
    for kind in ("cap", "price"):
        r = conn.execute("select data_key, since from data_flags where kind = %s", (kind,)).fetchone()
        if r is not None and r["data_key"] == flags_key(store) and r["since"] == since:
            continue
        f = flags(store, kind, first=since)
        save_flags(conn, store, kind, since, f)
        done[kind] = len(f)
    return done


def record_checks(conn, day: date, checks: Iterable[CheckResult], data_version: str | None = None) -> None:
    """把一次更新的检查结果写进 data_checks。data_version：提交成功才有。items 没有就写空。"""
    for c in checks:
        items = getattr(c, "items", ())
        conn.execute("insert into data_checks (day, data_version, name, level, ok, detail, items) "
                     "values (%s, %s, %s, %s, %s, %s, %s::jsonb)",
                     (day, data_version, c.name, c.level, c.ok, c.detail,
                      json.dumps(list(items), ensure_ascii=False, default=str) if items else None))


SPLIT_COLUMNS = ["sid", "symbol", "date", "value", "reason", "last_date", "days", "ratio", "close", "prev_close", "move"]


def pending_splits(conn, reviews: Reviews) -> pd.DataFrame:
    """最近一次拆股检查卡住、还没判过的拆股，列和 suspects 一样（sid、symbol、date、value、reason、last_date、days），
    外加 ratio、close、prev_close、move。value 是比例，date = last_date = 拆股日。
    从 data_checks.items 读：卡住的拆股可能只在那次没提交的数据里，从数据目录算不出来。
    最近一次检查通过了就是空的。"""
    row = conn.execute("select ok, items from data_checks where name = 'splits.consistent' "
                       "order by checked_at desc, id desc limit 1").fetchone()
    if row is None or row["ok"] or not row["items"]:
        return pd.DataFrame(columns=SPLIT_COLUMNS)
    x = pd.DataFrame([i for i in row["items"] if i.get("kind") == "split"])
    if x.empty:
        return pd.DataFrame(columns=SPLIT_COLUMNS)
    x = x.assign(date=pd.to_datetime(x["day"]), sid=x["sid"].astype("int64"))
    x = x[~_reviewed(x, reviews.verdicts("split"))]
    lo, hi = SPLIT_RANGE
    reason = [f"ratio {r.ratio:g}: split-day close {r.close:,.2f}, day before {r.prev_close:,.2f}, "
              f"{r.move:.2f}x the day before after the ratio (should be {lo:g}–{hi:g}x)" for r in x.itertuples()]
    x = x.assign(value=x["ratio"], reason=reason, last_date=x["date"], days=1)
    return x[SPLIT_COLUMNS].reset_index(drop=True)


def record_issues(conn, issues: Iterable[dict]) -> int:
    """把更新报告里的问题（UpdateReport.issues，或者 DataCheckFailed.issues）写进 data_issues。返回写了几条。
    已经有一条一模一样（种类、sid、详情都相同）还没处理的，不再写：流水线每 30 分钟重试一次，
    拆股待定这种每天重取都会再报一遍。"""
    n = 0
    for x in issues:
        detail = json.dumps(x.get("detail") or {}, ensure_ascii=False, default=str)
        if conn.execute("select 1 from data_issues where status = 'open' and kind = %s and sid is not distinct from %s "
                        "and detail = %s::jsonb limit 1", (x["kind"], x.get("sid"), detail)).fetchone():
            continue
        conn.execute("insert into data_issues (kind, sid, detail) values (%s, %s, %s)", (x["kind"], x.get("sid"), detail))
        n += 1
    return n


def open_issues(conn) -> int:
    return int(conn.execute("select count(*) as n from data_issues where status = 'open'").fetchone()["n"])


# —— 卡住了：后台的卡片和 ql data blocked ——

# 每项阻断级检查没过时怎么放行。fix：review = 在复核页逐条判；wait = 多半是 FMP 还没到齐，等下一次定时重试；
# code = 数据或代码本身有问题，要查清、修好合到 main 再跑。
RELEASE: dict[str, tuple[str, str]] = {
    "calendar.matches_exchange": ("wait", "Trading days in the data don't match the NYSE calendar. If FMP missed a day, wait for it; "
                                          "the next scheduled run retries. If it persists, the calendar library is probably out of date: "
                                          "upgrade exchange_calendars and merge to main"),
    "prices.has_day": ("wait", "SPY has no price for this day yet, most likely FMP is not complete; wait for the next scheduled retry"),
    "prices.coverage": ("wait", "Over 10% fewer securities have prices than the day before, most likely FMP is not complete; wait for the next scheduled retry. If it persists, check FMP's status"),
    "prices.fetch_failures": ("wait", "Too many securities could not be fetched, most likely FMP errors or rate limits; wait for the next scheduled retry"),
    "caps.coverage": ("wait", "Too many priced securities have no market cap, most likely FMP caps are not complete; wait for the next scheduled retry"),
    "keys.unique": ("code", "Duplicate primary keys: a bug in the code that writes data. Find the table, fix it, merge to main and rerun"),
    "known.not_null": ("code", "known_date is empty or not a trading day: a bug in the code that writes data. Fix it, merge to main and rerun"),
    "splits.consistent": ("review", "The raw price did not move by the split ratio. Check each price chart and mark it real or wrong; once all are reviewed, the next scheduled run goes through (the data itself is not changed)"),
}


def blocked(conn) -> dict | None:
    """数据更新现在卡没卡住、卡在哪；没卡住返回 None。
    看最近一次写进 data_checks 的检查（一次更新的检查在一个事务里写，checked_at 一样）：有阻断级没过、而且没提交，就是卡住了。
    返回 day（数据要更新到的交易日）、attempts（这一天没提交的次数）、first_failed_at、last_failed_at、
    checks（没过的阻断级：name、detail、fix、how、items，items 每条带上 verdict（没判是 None）和 issues
    （同一只证券还没处理的问题，比如之前记下的拆股待定））、pending（还没判的条数）。"""
    last = conn.execute("select max(checked_at) as t from data_checks").fetchone()["t"]
    if last is None:
        return None
    rows = conn.execute("select day, name, level, ok, detail, items, data_version from data_checks "
                        "where checked_at = %s order by id", (last,)).fetchall()
    bad = [r for r in rows if r["level"] == "block" and not r["ok"]]
    if not bad or any(r["data_version"] for r in rows):
        return None
    day = rows[0]["day"]
    tries = conn.execute("select count(distinct checked_at) as n, min(checked_at) as first from data_checks "
                         "where day = %s and data_version is null and level = 'block' and not ok", (day,)).fetchone()
    seen = {(r["kind"], r["sid"], r["day"]): r["verdict"] for r in conn.execute(
        "select kind, sid, day, verdict from data_reviews where kind = 'split'").fetchall()}
    sids = sorted({i["sid"] for r in bad for i in (r["items"] or [])})
    related: dict[int, list[dict]] = {}
    for x in conn.execute("select id, kind, sid, detail, created_at from data_issues where status = 'open' "
                          "and sid = any(%s) order by created_at, id", (sids,)).fetchall() if sids else []:
        related.setdefault(x["sid"], []).append(x)
    checks = []
    for r in bad:
        fix, how = RELEASE.get(r["name"], ("code", "No ready-made way to release: read the detail, find the cause, then fix it"))
        items = [{**i, "verdict": seen.get((i.get("kind"), i.get("sid"), date.fromisoformat(i["day"]))),
                  "issues": related.get(i["sid"], [])}
                 for i in (r["items"] or [])]
        checks.append({"name": r["name"], "detail": r["detail"], "fix": fix, "how": how, "items": items})
    pending = sum(1 for c in checks for i in c["items"] if i["verdict"] is None)
    return {"day": day, "attempts": int(tries["n"]), "first_failed_at": tries["first"], "last_failed_at": last,
            "checks": checks, "pending": pending}


def describe_blocked(b: dict | None) -> str:
    """给命令行打印的一段话。"""
    if b is None:
        return "Data is not blocked (the last check had no blocking failures, or it was committed)"
    when = lambda t: t.astimezone(NY).strftime("%m-%d %H:%M")          # noqa: E731
    lines = [f"Data is blocked for {b['day']}: {b['attempts']} attempts not committed (first {when(b['first_failed_at'])}, "
             f"last {when(b['last_failed_at'])}, New York time). The data was not committed, so grades will not be published."]
    for c in b["checks"]:
        lines += [f"  ✗ {c['name']}: {c['detail']}", f"    How to release: {c['how']}"]
        for i in c["items"]:
            state = {"real": "reviewed: real", "wrong": "reviewed: wrong"}.get(i["verdict"], "not reviewed")
            lines.append(f"    - {i.get('symbol') or '?'} (sid {i['sid']}) {i['day']} ratio {i['ratio']:g}: {state}")
            for x in i.get("issues", []):
                lines.append(f"      Open issue for the same security #{x['id']} {x['kind']} ({x['created_at']:%Y-%m-%d}): {x['detail']}")
    if b["pending"]:
        lines.append(f"{b['pending']} not reviewed yet: console Data → Review → Mismatched splits, "
                     f"or ql data review --kind split --symbol <symbol> --from <split day> --verdict real|wrong --by <name>")
    return "\n".join(lines)


# —— 旧复核表的导入 ——

def describe_suspects(s: pd.DataFrame, kind: ReviewKind) -> str:
    """给命令行打印的一段话。"""
    what = {"cap": "market caps", "price": "prices", "split": "splits (blocking the update)"}[kind]
    if s.empty:
        return f"No unreviewed suspect {what}"
    lines = [f"{len(s)} runs of suspect {what} waiting for review (record verdicts with ql data review):"]
    for r in s.itertuples():
        span = f"{r.date:%Y-%m-%d}" + (f" to {r.last_date:%Y-%m-%d} ({r.days} days)" if r.days > 1 else "")
        lines.append(f"  {r.symbol or '?':<8} sid {r.sid:<6} {span}  {r.reason}")
    return "\n".join(lines)


def sids_of(store: Store, symbols: Sequence[str]) -> dict[str, int]:
    """代码（对外或 FMP 的写法）-> sid，用现在的代码。命令行用。"""
    y = store.read("symbols", ["sid", "symbol_fmp", "symbol_pub"], "end_date is null")
    out = {}
    for s in symbols:
        hit = y[(y["symbol_pub"] == s) | (y["symbol_fmp"] == s)]
        if len(hit):
            out[s] = int(hit["sid"].iloc[0])
    return out



# —— 数据目录的说明 ——

BIASES = """\
## Known biases

- **Survivorship bias (only partly fixed)**: the security list is what was trading on the load day, plus new listings from
  daily updates, plus delisted names added back from FMP's delisted list by `ql data add-delisted` (2,550, 2026-11-19).
  FMP's delisted list is fairly complete after 2021 (900–3,500 a year), has only 100–230 a year for 2016–2020, and almost
  nothing before 2016 (TIF, EMC, YHOO, LNKD, RHT and Lehman are all missing). So most companies delisted in 2006–2020 are
  still missing, more so the earlier you go. Label backtest results with this; check main conclusions on 2021 onwards.
- **Price gaps in delisted securities**: a dozen or so of the added delisted securities have price gaps of over a year. Some
  are real (MXIM went to the pink sheets in 2008 and came back); some may be FMP joining two companies that reused the same
  symbol (VLI, MRVC, NILE, ...; prices differ by tens of times across the gap). Not handled automatically.
- **Restated statements**: on the first load, backfills and imports of old caches every period has only version 1, with the
  numbers FMP gave on the fetch day (possibly already restated); known dates come from FMP's current acceptance time.
  From go-live on, daily updates append a new version only when the numbers change.
- **Placeholder acceptance times**: some FMP statements have an acceptance time less than 10 days after period end, which
  is a placeholder. For these the known date is period end + 45 days (quarterly) / 90 days (annual), and known_imputed is true.
- **Sectors**: FMP only gives the current sector. The first sector seen for a security is treated as its sector all along
  (the first row is dated at the security's first_date); a new row is added only when it changes.
- **Consensus estimates**: FMP has no historical snapshots; from go-live on we store the one we see each day (in rotation).
  Nothing before go-live.
- **Earnings announcements**: no before/after market flag, so the known date is always the 2nd trading day after the announcement.
- **Market cap**: FMP's historical market cap; FMP sometimes uses later share counts or preferred-share prices. These are
  removed by human review (data_reviews), not by an automatic rule.
"""


def describe_store(store: Store) -> str:
    """数据目录的说明（Markdown）：每张表的范围和行数、每年有数据的证券数、已知的偏差。从数据现算。"""
    lines = ["# Data catalog", "", f"Generated by `ql data catalog` from data version `{store.version}`.", "",
             "## Tables", "", "| Table | Rows | Date range | Securities |", "|---|---:|---|---:|"]
    for name in store.tables():
        i = store.info(name)
        n = (int(store.sql(f'select count(distinct sid) as n from "{name}"')["n"].iloc[0])
             if "sid" in TABLES.get(name, TABLES["calendar"]).columns else "")
        span = f"{i['min_date']} to {i['max_date']}" if i["min_date"] else ""
        lines.append(f"| `{name}` | {i['rows']:,} | {span} | {n if n == '' else f'{n:,}'} |")
    year = {}
    for name, col, cond in (("prices_daily", "date", "true"), ("market_cap", "date", "true"),
                            ("statements", "period_end", "freq = 'Q'"), ("statements", "period_end", "freq = 'A'"),
                            ("earnings", "announce_date", "true"), ("ratings", "date", "true")):
        if not store.has(name):
            continue
        label = {"statements": "quarterly" if "Q" in cond else "annual"}.get(name, name)
        got = store.sql(f'select year("{col}") as y, count(distinct sid) as n from "{name}" where {cond} group by 1')
        for y, n in zip(got["y"], got["n"], strict=True):
            year.setdefault(int(y), {})[label] = int(n)
    if year:
        labels = list(dict.fromkeys(k for v in year.values() for k in v))
        lines += ["", "## Securities with data per year", "", "| Year | " + " | ".join(labels) + " |",
                  "|---|" + "---:|" * len(labels)]
        for y in sorted(year):
            lines.append(f"| {y} | " + " | ".join(f"{year[y].get(k, 0):,}" for k in labels) + " |")
    return "\n".join(lines) + "\n\n" + BIASES
