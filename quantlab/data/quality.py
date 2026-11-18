"""数据检查（契约 K10）。每项检查是一个小函数，返回一个 CheckResult。

级别：block（阻断）= 不通过就不提交这次更新、当天不发评级；warn（提醒）= 照常提交，在界面上标出来。
detail 用中文写，带关键数字。

每日更新在提交之前对"假如提交了会是什么样"的数据跑这些检查（Txn.preview()）。
"""
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Literal

from quantlab.data import calendar as cal
from quantlab.data.store import Store

MIN_COVERAGE = 0.90            # 今天有价格的证券数不低于前一个交易日的这个比例
MAX_FETCH_FAILURES = 0.02      # 取不到的证券最多占这个比例
MIN_CAP_COVERAGE = 0.95        # 有价格的证券里至少这个比例有市值
SPLIT_RANGE = (0.5, 2.0)       # 拆股日：原始收盘价 × ratio ÷ 前一天收盘价 应该落在这个范围里


@dataclass(frozen=True)
class CheckResult:
    name: str
    level: Literal["block", "warn"]
    ok: bool
    detail: str


def run_checks(store: Store, day: date, failed: int = 0, tracked: int = 0, restated: int = 0) -> list[CheckResult]:
    """对 store 跑全部检查。day：数据应该更新到的交易日。
    failed / tracked / restated：这次更新里取不到的证券数、该取的证券数、重取时发现被 FMP 改过的行数
    （只有更新过程知道；单独跑检查时不传，对应的检查按 0 算）。"""
    return [
        _calendar(store, day),
        _has_day(store, day),
        _coverage(store, day),
        _fetch_failures(failed, tracked),
        _splits(store, day),
        _caps(store, day),
        CheckResult("prices.restated", "warn", restated == 0,
                    f"重取的最近几天里，有 {restated} 行收盘价被 FMP 改过" if restated else "重取的最近几天没有被改过的价格"),
    ]


def blocking_failures(checks: list[CheckResult]) -> list[CheckResult]:
    return [c for c in checks if c.level == "block" and not c.ok]


def _calendar(store: Store, day: date) -> CheckResult:
    """数据里的交易日和纽交所的日历一致。不一致：要么 FMP 漏了一天，要么日历库该更新了。"""
    have = [d.date() for d in store.read("calendar", ["date"], "true order by date")["date"]]
    if not have:
        return CheckResult("calendar.matches_exchange", "block", False, "calendar 表是空的")
    have = [d for d in have if d <= day]                    # 只核对到 day 为止；数据比 day 新不算错
    if not have:
        return CheckResult("calendar.matches_exchange", "block", False, f"calendar 表里没有 {day} 及以前的日子")
    want = cal.sessions_between(have[0], day)
    missing, extra = sorted(set(want) - set(have)), sorted(set(have) - set(want))
    ok = not missing and not extra
    detail = (f"{have[0]} 到 {day} 共 {len(want):,} 个交易日，全部对得上" if ok else
              f"缺 {len(missing)} 天（{', '.join(map(str, missing[:5]))}），多 {len(extra)} 天（{', '.join(map(str, extra[:5]))}）")
    return CheckResult("calendar.matches_exchange", "block", ok, detail)


def _has_day(store: Store, day: date) -> CheckResult:
    n = store.sql("select count(*) as n from prices_daily p join symbols y on y.sid = p.sid "
                  "where p.date = ? and y.symbol_fmp = 'SPY'", [day])["n"].iloc[0]
    return CheckResult("prices.has_day", "block", bool(n), f"SPY {'有' if n else '没有'} {day} 的价格")


def _coverage(store: Store, day: date) -> CheckResult:
    prev = cal.prev_session(day)
    got = store.sql("select date, count(*) as n from prices_daily where date in (?, ?) group by date", [day, prev])
    n = {d.date(): int(k) for d, k in zip(got["date"], got["n"], strict=True)}
    today, before = n.get(day, 0), n.get(prev, 0)
    ok = today > 0 and (before == 0 or today >= MIN_COVERAGE * before)
    share = f"（{today / before:.1%}）" if before else ""
    return CheckResult("prices.coverage", "block", ok, f"{day} 有价格的证券 {today:,} 只，前一个交易日 {before:,} 只{share}")


def _fetch_failures(failed: int, tracked: int) -> CheckResult:
    share = failed / tracked if tracked else 0.0
    return CheckResult("prices.fetch_failures", "block", share <= MAX_FETCH_FAILURES,
                       f"该取 {tracked:,} 只证券，取不到 {failed:,} 只（{share:.1%}）")


def _splits(store: Store, day: date) -> CheckResult:
    """最近 10 天的拆股：拆股日的原始价应该按比例跳变。对不上说明拆股记错了，或者价格其实已经复权了。"""
    since = day - timedelta(days=10)
    rows = store.sql("""
        select s.sid, s.date, s.ratio, p.close, q.close as prev_close
        from splits s
        join prices_daily p on p.sid = s.sid and p.date = s.date
        asof join prices_daily q on q.sid = s.sid and q.date < s.date
        where s.date > ? and s.date <= ?""", [since, day])
    if rows.empty:
        return CheckResult("splits.consistent", "block", True, "最近 10 天没有拆股")
    move = rows["close"] * rows["ratio"] / rows["prev_close"]
    bad = rows[(move < SPLIT_RANGE[0]) | (move > SPLIT_RANGE[1])]
    detail = (f"最近 10 天的 {len(rows)} 次拆股，价格都按比例跳变了" if bad.empty else
              f"{len(bad)} 次拆股的价格没有按比例跳变：sid {', '.join(str(int(s)) for s in bad['sid'][:8])}")
    return CheckResult("splits.consistent", "block", bad.empty, detail)


def _caps(store: Store, day: date) -> CheckResult:
    got = store.sql("""
        select count(*) as priced, count(c.market_cap) as capped
        from prices_daily p left join market_cap c on c.sid = p.sid and c.date = p.date
        where p.date = ?""", [day]).iloc[0]
    priced, capped = int(got["priced"]), int(got["capped"])
    ok = priced > 0 and capped >= MIN_CAP_COVERAGE * priced
    share = f"（{capped / priced:.1%}）" if priced else ""
    return CheckResult("caps.coverage", "block", ok, f"{day} 有价格的 {priced:,} 只证券里，{capped:,} 只有市值{share}")
