"""数据检查、可疑值和人工复核（契约 K10）。

检查：每项是一个小函数，返回一个 CheckResult。级别 block（阻断）= 不通过就不提交这次更新、当天不发评级；
warn（提醒）= 照常提交，在界面上标出来。detail 用中文写，带关键数字。
每日更新在提交之前对"假如提交了会是什么样"的数据跑这些检查（Txn.preview()）。

可疑值（规则从旧 qf/data/caps.py、spikes.py 搬来，只负责**找出来**，不自动改；Allen 10/26 的决定）：
- 可疑市值：市值超过"报表股本 × 收盘价"的 3 倍、而且换手率低于 1%；或者市值比前一天跳了 1.5 倍以上、价格却没跳。
- 可疑价格：一天涨跌超过 50%，第二天又回到原来的 20% 以内。
两种都只看市值 $10 亿以上的。人判过的（不论真假）不再列出；判为"错"的值，DataPortal 读的时候剔除。

判决存在数据库的 data_reviews 表（sql/030）。DbReviews 是给 DataPortal 用的数据库实现，MemoryReviews 是内存实现。
"""
import csv
import json
from collections.abc import Callable, Iterable, Sequence
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path
from typing import Literal, Protocol

import pandas as pd

from quantlab.contracts.schemas import TABLES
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
COME_BACK = 0.2                # ……第二天回到前一天收盘的 20% 以内
SUSPECT_SESSIONS = 10          # 每日检查只看最近这么多个交易日的可疑值
ADJUST_TOLERANCE = 0.005       # 自己推的全复权日收益和 FMP 的差超过 0.5% 算对不上
ADJUST_MAX_BAD = 0.02          # 对不上的证券最多占抽样的这个比例
FRESH_MIN = 0.9                # 前几天公告了的公司，至少这个比例已经有了那一期的报表
FX_STALE_SESSIONS = 5          # 用到的币种，最近这么多个交易日里要有汇率
FX_JUMP = 0.15                 # 汇率一天变动超过 15% 要人看

Kind = Literal["cap", "price"]


@dataclass(frozen=True)
class CheckResult:
    name: str
    level: Literal["block", "warn"]
    ok: bool
    detail: str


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
        _splits(store, day),
        _caps(store, day),
        _rows_jump(store),
        CheckResult("prices.restated", "warn", restated == 0,
                    f"重取的最近几天里，有 {restated} 行收盘价被 FMP 改过" if restated else "重取的最近几天没有被改过的价格"),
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
                                  f"复核队列里有 {open_issues:,} 个没处理的问题" if open_issues else "复核队列是空的"))
    return checks


def blocking_failures(checks: list[CheckResult]) -> list[CheckResult]:
    return [c for c in checks if c.level == "block" and not c.ok]


# —— 阻断级 ——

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
            bad.append(f"{name} 有 {int(got['n']) - int(got['k']):,} 行重复")
    return CheckResult("keys.unique", "block", not bad,
                       "；".join(bad) if bad else f"{len(store.tables())} 张表的主键都不重复")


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
            bad.append(f"{name} 有 {nulls:,} 行 known_date 是空的")
        if len(off):
            example = ", ".join(str(d.date()) for d in off["known_date"][:3])
            bad.append(f"{name} 有 {int(off['n'].sum()):,} 行 known_date 不是交易日（{example}）")
    return CheckResult("known.not_null", "block", not bad, "；".join(bad) if bad else "known_date 都有值，而且都是交易日")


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


# —— 提醒级 ——

def _rows_jump(store: Store, history: int = 20) -> CheckResult:
    """每张表这次多出来的行数（按交易日摊平），和最近几次每日更新比：变少了，或者比以前最多的一次还多两倍以上，就提醒。"""
    chain = _manifests(store, history + 1)
    if len(chain) < 2:
        return CheckResult("rows.jump", "warn", True, "没有上一个版本，不比")
    deltas = [_delta(a, b) for a, b in zip(chain, chain[1:], strict=False)
              if a.get("note", "").startswith("每日更新") or a is chain[0]]
    now, past = deltas[0], deltas[1:]
    if len(past) < 5:
        return CheckResult("rows.jump", "warn", True, f"以前的每日更新只有 {len(past)} 次，还不够比")
    odd = []
    for table, n in sorted(now.items()):
        before = [d.get(table, 0) for d in past]
        top = max(before)
        if n < 0 or n > 3 * top + 100:
            odd.append(f"{table} {n:+,.0f} 行/天（以前最多 {top:,.0f}）")
    return CheckResult("rows.jump", "warn", not odd,
                       "；".join(odd) if odd else f"各表新增的行数和最近 {len(past)} 次更新相比都正常")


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
        return CheckResult("statements.fresh", "warn", True, "还没有 earnings 表，不查")
    sessions = cal.sessions_between(day - timedelta(days=14), day)
    if len(sessions) < 6:
        return CheckResult("statements.fresh", "warn", True, "交易日不够，不查")
    lo, hi = sessions[-6], sessions[-4]
    got = store.sql("""
        select e.sid, e.announce_date,
               exists (select 1 from statements s where s.sid = e.sid and s.freq = 'Q'
                       and s.period_end <= e.announce_date and s.period_end >= e.announce_date - 120) as have
        from earnings e join securities c on c.sid = e.sid
        where e.announce_date >= ? and e.announce_date <= ? and e.eps_actual is not null
          and c.security_type = 'common' and not c.is_adr and c.last_date is null""", [lo, hi])
    if got.empty:
        return CheckResult("statements.fresh", "warn", True, f"{lo} 到 {hi} 没有公告了财报的公司")
    share = got["have"].mean()
    missing = got.loc[~got["have"], "sid"].astype(int).tolist()
    detail = f"{lo} 到 {hi} 公告了财报的 {len(got):,} 家公司，{int(got['have'].sum()):,} 家已经有那一期的报表（{share:.0%}）"
    if missing:
        detail += f"；没有的 sid：{', '.join(map(str, missing[:8]))}"
    return CheckResult("statements.fresh", "warn", share >= FRESH_MIN, detail)


def _fx_coverage(store: Store, day: date) -> CheckResult:
    """报表里用到的币种（不含美元），最近 FX_STALE_SESSIONS 个交易日里都有汇率。没有就换算不了，M2 的基本面因子会是空的。"""
    used = store.sql("select distinct upper(currency) as c from statements "
                     "where currency is not null and upper(currency) <> 'USD'")["c"].tolist()
    if not used:
        return CheckResult("fx.coverage", "warn", True, "报表里只有美元")
    cut = cal.sessions_between(day - timedelta(days=20), day)[-FX_STALE_SESSIONS]
    have = store.sql("select currency, max(date) as last from fx_daily where date <= ? group by 1", [day])
    last = dict(zip(have["currency"], have["last"], strict=True))
    stale = sorted(c for c in used if c not in last or last[c] < pd.Timestamp(cut))
    detail = (f"报表里用到的 {len(used)} 种外币，最近 {FX_STALE_SESSIONS} 个交易日都有汇率" if not stale else
              f"报表里用到的 {len(used)} 种外币里，{len(stale)} 种最近 {FX_STALE_SESSIONS} 个交易日没有汇率："
              + ", ".join(f"{c}（{last[c].date() if c in last else '没有'}）" for c in stale[:8]))
    return CheckResult("fx.coverage", "warn", not stale, detail)


FF_STALE_DAYS = 75     # French 晚 3–4 周发布；最新一个月的月末离今天超过 75 天，多半是我们没取到或者他停更了


def _ff_fresh(store: Store, day: date) -> CheckResult:
    """Fama-French 因子（研究用）：最新一个月的月末离 day 不超过 FF_STALE_DAYS 天。提醒级：它不影响评级。"""
    last = store.sql("select max(date) as d from ff_factors where freq = 'M'")["d"].iloc[0]
    if pd.isna(last):
        return CheckResult("ff.fresh", "warn", False, "ff_factors 里没有月度数据")
    age = (pd.Timestamp(day) - pd.Timestamp(last)).days
    return CheckResult("ff.fresh", "warn", age <= FF_STALE_DAYS,
                       f"Fama-French 月度到 {pd.Timestamp(last).date()}，离今天 {age} 天（超过 {FF_STALE_DAYS} 天提醒）")


def _fx_jumps(store: Store, day: date) -> CheckResult:
    """最近 SUSPECT_SESSIONS 个交易日里，汇率一天变动超过 15% 的：多半是 FMP 的错值，要人看。"""
    first = cal.sessions_between(day - timedelta(days=30), day)[-SUSPECT_SESSIONS:][0]
    x = store.sql("""
        select * from (
            select currency, date, usd_per_unit, lag(usd_per_unit) over (partition by currency order by date) as prev
            from fx_daily where date >= ?::date - 20 and date <= ?)
        where date >= ? and abs(usd_per_unit / prev - 1) > ?""", [first, day, first, FX_JUMP])
    if x.empty:
        return CheckResult("fx.jumps", "warn", True, f"最近 {SUSPECT_SESSIONS} 个交易日没有一天变动超过 {FX_JUMP:.0%} 的汇率")
    items = ", ".join(f"{r.currency} {r.date:%m-%d}（{r.usd_per_unit / r.prev - 1:+.0%}）" for r in x.head(8).itertuples())
    return CheckResult("fx.jumps", "warn", False, f"最近 {SUSPECT_SESSIONS} 个交易日有 {len(x)} 个汇率一天变动超过 {FX_JUMP:.0%}，要人看：{items}")


def _suspect_count(store: Store, day: date, kind: Kind, reviews: "Reviews | None") -> CheckResult:
    first = cal.sessions_between(day - timedelta(days=30), day)[-SUSPECT_SESSIONS:][0]
    s = suspects(store, kind, reviews or MemoryReviews(), first=first, last=day)
    what = "市值" if kind == "cap" else "价格"
    if s.empty:
        return CheckResult(f"{kind}s.suspects", "warn", True, f"最近 {SUSPECT_SESSIONS} 个交易日没有没判过的可疑{what}")
    names = ", ".join(f"{r.symbol} {r.date:%m-%d}" for r in s.head(6).itertuples())
    return CheckResult(f"{kind}s.suspects", "warn", False,
                       f"最近 {SUSPECT_SESSIONS} 个交易日有 {len(s)} 个可疑{what}等人看：{names}")


def compare_adjusted(own: pd.DataFrame, fmp: pd.DataFrame, sampled: int) -> CheckResult:
    """自己推的全复权日收益和 FMP 分红复权价的日收益比。纯函数。
    own、fmp：列 sid、date、ret（日收益）。sampled：抽了多少只证券（取不到的也算在里面）。
    一只证券只要有一天差超过 0.5% 就算对不上；对不上的超过抽样的 2% 就提醒。"""
    both = own.merge(fmp, on=["sid", "date"], suffixes=("_own", "_fmp")).dropna()
    if both.empty:
        return CheckResult("adjust.matches_fmp", "warn", True, f"抽了 {sampled} 只，没有能比的日子")
    diff = (both["ret_own"] - both["ret_fmp"]).abs()
    bad = sorted(both.loc[diff > ADJUST_TOLERANCE, "sid"].astype(int).unique())
    n = both["sid"].nunique()
    detail = (f"抽 {sampled} 只、能比的 {n} 只、{len(both):,} 个交易日：日收益最大差 {diff.max():.4f}，"
              f"差超过 {ADJUST_TOLERANCE:.1%} 的证券 {len(bad)} 只")
    if bad:
        detail += f"（sid {', '.join(map(str, bad[:8]))}）"
    return CheckResult("adjust.matches_fmp", "warn", len(bad) <= ADJUST_MAX_BAD * max(n, 1), detail)


# —— 可疑值 ——

class Reviews(Protocol):
    """人工复核的判决。verdicts 返回列 sid、date、verdict（"real" / "wrong"）。"""

    def verdicts(self, kind: Kind) -> pd.DataFrame: ...


@dataclass
class MemoryReviews:
    """内存里的判决。rows：列 kind、sid、date、verdict。测试和没有数据库时用。"""
    rows: pd.DataFrame = field(default_factory=lambda: pd.DataFrame(columns=["kind", "sid", "date", "verdict"]))

    def verdicts(self, kind: Kind) -> pd.DataFrame:
        r = self.rows[self.rows["kind"] == kind]
        return pd.DataFrame({"sid": r["sid"].astype("int64"), "date": pd.to_datetime(r["date"]),
                             "verdict": r["verdict"]}).reset_index(drop=True)

    def set(self, kind: Kind, sid: int, day: date, verdict: str) -> None:
        keep = ~((self.rows["kind"] == kind) & (self.rows["sid"] == sid) & (pd.to_datetime(self.rows["date"]) == pd.Timestamp(day)))
        new = pd.DataFrame([{"kind": kind, "sid": sid, "date": pd.Timestamp(day), "verdict": verdict}])
        self.rows = pd.concat([self.rows[keep], new], ignore_index=True) if keep.any() else new


class DbReviews:
    """数据库里的判决（data_reviews 表）。connect：() -> 数据库连接的上下文管理器。
    每种判决第一次用到时读一次，之后用缓存（一次运行里判决不会变）；要重新读就新建一个。"""

    def __init__(self, connect: Callable):
        self._connect = connect
        self._cache: dict[str, pd.DataFrame] = {}

    def verdicts(self, kind: Kind) -> pd.DataFrame:
        if kind not in self._cache:
            with self._connect() as conn:
                rows = conn.execute("select sid, day, verdict from data_reviews where kind = %s order by sid, day",
                                    (kind,)).fetchall()
            self._cache[kind] = pd.DataFrame({"sid": pd.Series([r["sid"] for r in rows], dtype="int64"),
                                              "date": pd.to_datetime(pd.Series([r["day"] for r in rows], dtype=object)),
                                              "verdict": pd.Series([r["verdict"] for r in rows], dtype=object)})
        return self._cache[kind]


def suspects(store: Store, kind: Kind, reviews: Reviews, *, first: date | None = None,
             last: date | None = None) -> pd.DataFrame:
    """还没有判决的可疑值：列 sid、symbol、date、value、reason，外加 last_date、days。
    连着几个交易日都可疑的算一段，只出一行：date 是这一段的第一天，last_date 是最后一天，days 是天数，
    value 是第一天的值。判过的日子不算在段里。first / last：只看这段日子（默认全部）。按市值从大到小排。"""
    if kind == "cap":
        flagged = _cap_flags(store, first, last)
    elif kind == "price":
        flagged = _price_flags(store, first, last)
    else:
        raise ValueError(f"kind 只能是 cap 或 price，不是 {kind!r}")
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
        args.append(last + timedelta(days=10))       # 价格的规则要看后一天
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
            parts.append(f"市值 ${r.market_cap / 1e9:,.1f}B 是报表股本 × 收盘价的 {r.shares_x:.1f} 倍，日均换手 {r.turnover:.2%}")
        if r.by_jump:
            parts.append(f"市值比前一天变成 {r.market_cap / r.prev_cap:.2f} 倍，价格只变成 "
                         f"{r.close * r.ratio / r.prev_close:.2f} 倍")
        reasons.append("；".join(parts))
    return x.assign(reason=reasons)


def _price_flags(store: Store, first: date | None, last: date | None) -> pd.DataFrame:
    cond, args = _span(first, last, 20)
    x = store.sql(f"""
        with p as (
            select p.sid, p.date, p.close, coalesce(s.ratio, 1.0) as ratio,
                   row_number() over w as rn,
                   lag(p.close) over w as prev_close, lead(p.close) over w as next_close,
                   lead(coalesce(s.ratio, 1.0)) over w as next_ratio
            from (select * from prices_daily where {cond}) p
            left join splits s on s.sid = p.sid and s.date = p.date
            window w as (partition by p.sid order by p.date)
        )
        select p.*, c.market_cap as prev_cap
        from p asof join (select sid, date, market_cap from market_cap where {cond}) c
             on c.sid = p.sid and c.date < p.date
        where c.market_cap >= ?""", [*args, *args, LARGE])
    x = _within(x, first, last)
    if x.empty:
        return x.assign(value=[], reason=[])
    # 换成第二天的股数口径：拆股当天的原始价跳变不算
    before = x["prev_close"] / (x["ratio"] * x["next_ratio"])
    today = x["close"] / x["next_ratio"]
    move, back = today / before - 1, x["next_close"] / before - 1
    hit = ((move.abs() > SPIKE) & (back.abs() <= COME_BACK)).fillna(False).astype(bool).to_numpy()
    x = x.assign(move=move, back=back)[hit]
    x = x.assign(value=x["close"], _size=x["prev_cap"])
    reasons = [f"收盘 {r.close:,.2f}，前一天 {r.prev_close:,.2f}（{r.move:+.0%}），第二天 {r.next_close:,.2f}（回到前一天的 {r.back:+.0%}）"
               for r in x.itertuples(index=False)]
    return x.assign(reason=reasons)


def _within(x: pd.DataFrame, first: date | None, last: date | None) -> pd.DataFrame:
    if first is not None:
        x = x[x["date"] >= pd.Timestamp(first)]
    if last is not None:
        x = x[x["date"] <= pd.Timestamp(last)]
    return x.reset_index(drop=True)


# —— 判决、检查结果、问题：写数据库 ——

def set_verdict(conn, kind: Kind, sid: int, day: date, verdict: Literal["real", "wrong"], by: str, note: str = "") -> None:
    """记一条判决（同一天再判一次就覆盖）。conn：一个打开的数据库连接（core.db.connect）。"""
    if kind not in ("cap", "price"):
        raise ValueError(f"kind 只能是 cap 或 price，不是 {kind!r}")
    if verdict not in ("real", "wrong"):
        raise ValueError(f"verdict 只能是 real 或 wrong，不是 {verdict!r}")
    if not by:
        raise ValueError("要写明是谁判的")
    conn.execute("""
        insert into data_reviews (kind, sid, day, verdict, set_by, note) values (%s, %s, %s, %s, %s, %s)
        on conflict (kind, sid, day) do update
        set verdict = excluded.verdict, set_by = excluded.set_by, note = excluded.note, set_at = now()""",
                 (kind, int(sid), day, verdict, by, note))


def set_verdict_range(conn, kind: Kind, sid: int, first: date, last: date, verdict: Literal["real", "wrong"],
                      by: str, note: str = "") -> int:
    """给一段日子里的每个交易日都记同一个判决（一段连着的可疑市值常常要一起判）。返回记了几天。"""
    days = cal.sessions_between(first, last)
    for d in days:
        set_verdict(conn, kind, sid, d, verdict, by, note)
    return len(days)


def record_checks(conn, day: date, checks: Iterable[CheckResult], data_version: str | None = None) -> None:
    """把一次更新的检查结果写进 data_checks。data_version：提交成功才有。"""
    for c in checks:
        conn.execute("insert into data_checks (day, data_version, name, level, ok, detail) values (%s, %s, %s, %s, %s, %s)",
                     (day, data_version, c.name, c.level, c.ok, c.detail))


def record_issues(conn, issues: Iterable[dict]) -> int:
    """把更新报告里的问题（UpdateReport.issues）写进 data_issues。返回写了几条。"""
    n = 0
    for x in issues:
        conn.execute("insert into data_issues (kind, sid, detail) values (%s, %s, %s)",
                     (x["kind"], x.get("sid"), json.dumps(x.get("detail") or {}, ensure_ascii=False, default=str)))
        n += 1
    return n


def open_issues(conn) -> int:
    return int(conn.execute("select count(*) as n from data_issues where status = 'open'").fetchone()["n"])


# —— 旧复核表的导入 ——

@dataclass
class ImportReport:
    rows: int = 0                                         # 写了多少条判决（每个交易日一条）
    matched: list[str] = field(default_factory=list)      # "CIK 代码 -> sid"
    unmatched: list[str] = field(default_factory=list)    # 对不上 sid 的旧记录


def import_legacy_reviews(conn, store: Store, cap_csv: Path, price_csv: Path, today: date,
                          by: str = "导入旧复核表") -> ImportReport:
    """把旧系统的 cap_reviews.csv 和 price_reviews.csv 导入 data_reviews。

    旧表的 sid 是 CIK，加一个当时的代码。这里先按 CIK 找证券；同一个 CIK 有几只证券时，用代码（现在的或以前的）挑。
    市值的判决是按月的范围（最后一个月为空 = 一直到现在），展开成范围里的每个交易日，各记一条；
    价格的判决是单独一天。对不上的列在报告里，不写。"""
    report = ImportReport()
    sec = store.read("securities", ["sid", "cik"])
    sym = store.read("symbols", ["sid", "symbol_fmp"])
    for row in _csv_rows(cap_csv):
        sid = _match_sid(row["sid"], row["ticker"], sec, sym)
        label = f"{row['ticker']}（CIK {row['sid']}）"
        if sid is None:
            report.unmatched.append(f"市值 {label}")
            continue
        report.matched.append(f"{label} -> {sid}")
        lo = pd.Period(row["first"], "M").start_time.date()
        hi = pd.Period(row["last"], "M").end_time.date() if row["last"] else today
        note = f"{row['reason']}（旧 cap_reviews.csv：{row['first']} 到 {row['last'] or '现在'}）"
        report.rows += set_verdict_range(conn, "cap", sid, lo, min(hi, today), row["verdict"], by, note)
    for row in _csv_rows(price_csv):
        sid = _match_sid(row["sid"], row["ticker"], sec, sym)
        label = f"{row['ticker']}（CIK {row['sid']}）"
        if sid is None:
            report.unmatched.append(f"价格 {label}")
            continue
        report.matched.append(f"{label} -> {sid}")
        set_verdict(conn, "price", sid, date.fromisoformat(row["date"]), row["verdict"], by,
                    f"{row['reason']}（旧 price_reviews.csv）")
        report.rows += 1
    return report


def _csv_rows(path: Path) -> list[dict]:
    lines = [x for x in Path(path).read_text().splitlines() if x and not x.startswith("#")]
    return list(csv.DictReader(lines))


def _match_sid(cik: str, ticker: str, sec: pd.DataFrame, sym: pd.DataFrame) -> int | None:
    digits = "".join(ch for ch in str(cik) if ch.isdigit())
    same = sec[sec["cik"] == digits.zfill(10)]["sid"].astype(int).tolist() if digits else []
    named = set(sym.loc[sym["symbol_fmp"].isin([ticker, ticker.replace(".", "-")]), "sid"].astype(int))
    if len(same) == 1:
        return same[0]
    hit = [s for s in same if s in named] if same else sorted(named)
    return hit[0] if len(hit) == 1 else None


def describe_suspects(s: pd.DataFrame, kind: Kind) -> str:
    """给命令行打印的一段话。"""
    what = "市值" if kind == "cap" else "价格"
    if s.empty:
        return f"没有没判过的可疑{what}"
    lines = [f"{len(s)} 段可疑{what}等人看（ql data review 记判决）："]
    for r in s.itertuples():
        span = f"{r.date:%Y-%m-%d}" + (f" 到 {r.last_date:%Y-%m-%d}（{r.days} 天）" if r.days > 1 else "")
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
## 已知的偏差

- **幸存者偏差（只补上了一部分）**：证券名单是装载那天还在交易的，加上每日更新里新上市的，再加上 `ql data add-delisted`
  从 FMP 退市名单补回来的（2,550 只，2026-11-19）。FMP 的退市名单 2021 年以后比较全（每年 900–3,500 条），
  2016–2020 年每年只有 100–230 条，2016 年以前几乎没有（TIF、EMC、YHOO、LNKD、RHT、雷曼都不在）。
  所以 2006–2020 年退市的公司大多还是缺的，越早缺得越多。回测结果都要标注，主要结论另看 2021 年以后（PRD 5.5 节）。
- **退市证券的价格断口**：补回来的退市证券里有十几只价格中间断了一年以上，有的是真的（MXIM 2008 年降到粉单又回来），
  有的可能是 FMP 把重用同一代码的两家公司接在了一起（VLI、MRVC、NILE 等，断口两边价格差几十倍）。没有自动处理。
- **报表的重述**：首次装载、回填和导入旧缓存时，每个报告期都只有版本 1，数字是取数那天 FMP 给的（可能已经是重述后的），
  可知日期来自 FMP 现在给的接收时间。从上线那天起，每日更新发现数字变了才会追加新版本（PRD 5.3 节）。
- **占位的接收时间**：FMP 有一部分报表的接收时间离报告期末不到 10 天，是占位值。这些按"报告期末 + 45 天（季报）
  / 90 天（年报）"推算可知日期，known_imputed 为真。
- **行业**：FMP 只给现在的行业。一只证券第一次看到的行业被当成它一直以来的行业（第一行的日期是证券的 first_date），
  之后变了才加新行。
- **一致预期**：FMP 没有历史快照，只从上线那天起每天（轮着）存我们看到的那一份。上线以前没有。
- **财报公告**：没有盘前盘后，可知日期一律按公告日后第 2 个交易日。
- **市值**：用 FMP 的历史市值；FMP 有时用了后来的股本或优先股的价格，这些靠人工复核（data_reviews）剔除，不用自动规则。
"""


def describe_store(store: Store) -> str:
    """数据目录的说明（Markdown）：每张表的范围和行数、每年有数据的证券数、已知的偏差。从数据现算。"""
    lines = ["# 数据目录的说明", "", f"由 `ql data catalog` 从数据版本 `{store.version}` 生成。", "",
             "## 每张表", "", "| 表 | 行数 | 日期范围 | 证券数 |", "|---|---:|---|---:|"]
    for name in store.tables():
        i = store.info(name)
        n = (int(store.sql(f'select count(distinct sid) as n from "{name}"')["n"].iloc[0])
             if "sid" in TABLES.get(name, TABLES["calendar"]).columns else "")
        span = f"{i['min_date']} 到 {i['max_date']}" if i["min_date"] else ""
        lines.append(f"| `{name}` | {i['rows']:,} | {span} | {n if n == '' else f'{n:,}'} |")
    year = {}
    for name, col, cond in (("prices_daily", "date", "true"), ("market_cap", "date", "true"),
                            ("statements", "period_end", "freq = 'Q'"), ("statements", "period_end", "freq = 'A'"),
                            ("earnings", "announce_date", "true"), ("ratings", "date", "true")):
        if not store.has(name):
            continue
        label = {"statements": "季报" if "Q" in cond else "年报"}.get(name, name)
        got = store.sql(f'select year("{col}") as y, count(distinct sid) as n from "{name}" where {cond} group by 1')
        for y, n in zip(got["y"], got["n"], strict=True):
            year.setdefault(int(y), {})[label] = int(n)
    if year:
        labels = list(dict.fromkeys(k for v in year.values() for k in v))
        lines += ["", "## 每年有数据的证券数", "", "| 年 | " + " | ".join(labels) + " |",
                  "|---|" + "---:|" * len(labels)]
        for y in sorted(year):
            lines.append(f"| {y} | " + " | ".join(f"{year[y].get(k, 0):,}" for k in labels) + " |")
    return "\n".join(lines) + "\n\n" + BIASES
