"""时点读取：读 core 和 features 层数据的唯一入口；也读你自己放在 data/mine/ 的表（mine()，quantlab/data/mine.py）。

DataPortal 带着一个"现在是什么时候"（as_of，美东时间）。它返回的每一行都满足 known_date <= visible_through，
也就是"在所问的时刻已经可知"。因子、模型、算法都通过它取数据，所以想看未来也看不到。

除了写数据的一方（quantlab/data/ 的接入和更新）和 Store 自己的测试，任何代码都不直接用 Store.read。
评估和模拟要看未来时用 DataPortal(store, as_of=None)，这种代码只能出现在 quantlab/research/ 和引擎的评估部分。

约定：
- 参数里的日期接受 datetime.date；返回的表里日期列是 datetime64[ns]。
- sids=None 表示全部证券。
"""
import bisect
from collections.abc import Sequence
from datetime import date, datetime, time
from typing import Literal

import numpy as np
import pandas as pd

from quantlab.contracts.errors import NotVisible
from quantlab.contracts.schemas import FEATURE_BASE, STATEMENT_ITEMS, TABLES
from quantlab.core import NY

from . import calendar as cal
from .store import Store

CLOSE, HALF_DAY_CLOSE = time(16, 0), time(13, 0)
CAP_MAX_AGE_DAYS = 10          # market_cap() 取最近的一行；比这更旧的不算数


class _Shared:
    """不随时钟变的缓存。at() 得到的对象之间共用。"""

    def __init__(self, store: Store):
        c = store.read("calendar", where="true order by date")
        self.calendar: list[date] = [d.date() for d in c["date"]]
        self.half_days: set[date] = {d.date() for d in c.loc[c["is_half_day"].astype(bool), "date"]}
        self.events: pd.DataFrame | None = None           # 全部公司行为的乘数，见 _events()
        self.mine: dict[str, tuple[float, pd.DataFrame]] = {}   # data/mine/ 的表：名字 -> (文件修改时间, 内容)


class DataPortal:
    def __init__(self, store: Store, as_of: datetime | date | None = None, reviews=None, _shared: _Shared | None = None):
        """as_of：现在是什么时候（美东）。
        - datetime：这个时刻。收盘（16:00，半日市 13:00）之前，当天的数据不可见。不带时区的按美东算。
        - date：这一天的 00:00（开盘前），所以当天的数据不可见。
        - None：数据的最后一天收盘之后，全部可见（研究用）。
        reviews：人工复核的判决；给了就在读市值和价格时剔除判为"错"的值。"""
        self.store, self.reviews = store, reviews
        self._shared = _shared or _Shared(store)
        days = self._shared.calendar
        if as_of is None:
            self.as_of = datetime.combine(days[-1] if days else date.min, time(23, 59), NY)
        elif isinstance(as_of, datetime):
            self.as_of = as_of.astimezone(NY) if as_of.tzinfo else as_of.replace(tzinfo=NY)
        else:
            self.as_of = datetime.combine(as_of, time(0, 0), NY)
        today = self.as_of.date()
        i = bisect.bisect_right(days, today) - 1          # today 当天或之前最近的交易日
        if i >= 0 and days[i] == today:
            closes = HALF_DAY_CLOSE if today in self._shared.half_days else CLOSE
            if self.as_of.time() < closes:
                i -= 1                                    # 今天是交易日但还没收盘：今天不可见
        self.visible_through: date = days[i] if i >= 0 else date.min

    def at(self, as_of) -> "DataPortal":
        """换一个时刻，共用底下的缓存。和重新构造一个的行为完全一样。"""
        return DataPortal(self.store, as_of, self.reviews, _shared=self._shared)

    # —— 日历 ——

    def sessions(self, first: date | None = None, last: date | None = None) -> list[date]:
        """可见的交易日，升序。只到 visible_through。"""
        days = self._shared.calendar
        hi = bisect.bisect_right(days, min(last, self.visible_through) if last else self.visible_through)
        lo = bisect.bisect_left(days, first) if first else 0
        return days[lo:hi]

    def session_offset(self, d: date, n: int) -> date:
        """n > 0：d 之后（不含 d）第 n 个交易日。n < 0：d 之前（不含 d）第 |n| 个交易日。n = 0：d 自己。
        在数据的日历范围内用数据里的交易日；超出的部分（未来）用纽交所的日历。"""
        if n == 0:
            return d
        days = self._shared.calendar
        if n > 0:
            i = bisect.bisect_right(days, d) + n - 1
            if days and i < len(days):
                return days[i]
            out, left = (days[-1], i - len(days) + 1) if days and d <= days[-1] else (d, n)
            for _ in range(left):
                out = cal.next_session(out)
            return out
        i = bisect.bisect_left(days, d) + n
        if days and i >= 0 and d <= cal.next_session(days[-1]):
            return days[i]
        out = d
        for _ in range(-n):
            out = cal.prev_session(out)
        return out

    # —— 证券 ——

    def securities(self) -> pd.DataFrame:
        """可见的证券，行索引 sid。除 securities 的列外，带当时生效的代码 symbol_fmp、symbol_pub。"""
        vt = self.visible_through
        return self.store.sql("""
            select s.*, y.symbol_fmp, y.symbol_pub
            from securities s
            left join (
                select sid, symbol_fmp, symbol_pub,
                       row_number() over (partition by sid order by start_date desc) as rn
                from symbols where known_date <= ? and start_date <= ?
            ) y on y.sid = s.sid and y.rn = 1
            where s.known_date <= ?
            order by s.sid""", [vt, vt, vt]).set_index("sid")

    def symbols(self, sids: Sequence[int] | None = None, kind: Literal["pub", "fmp"] = "pub") -> pd.Series:
        """sid -> 当时的代码。"""
        s = self.securities()[f"symbol_{kind}"]
        return s if sids is None else s.reindex(pd.Index(list(sids), name="sid"))

    def sids(self, symbols: Sequence[str], kind: Literal["pub", "fmp"] = "pub") -> pd.Series:
        """代码 -> sid，按当时生效的代码找。找不到的不在结果里。"""
        col = f"symbol_{kind}"
        s = self.securities().reset_index()
        s = s[s[col].isin(list(symbols))]
        alive = s["last_date"].isna() | (s["last_date"] >= pd.Timestamp(self.visible_through))
        s = s.assign(_alive=alive).sort_values(["_alive", "sid"], ascending=[False, True]).drop_duplicates(col)
        return pd.Series(s["sid"].to_numpy(), index=pd.Index(s[col], name="symbol"), name="sid").astype("int32")

    # —— 价格 ——

    def prices(self, sids: Sequence[int] | None = None, fields: Sequence[str] = ("close",),
               first: date | None = None, last: date | None = None, bars: int | None = None,
               adjust: Literal["raw", "split", "total"] = "total") -> pd.DataFrame:
        """长表：行索引 (sid, date)，列是 fields（open、high、low、close、volume 里的若干个）。
        first/last 给日期范围；bars 给"到 last 为止最近 N 个交易日"。last 默认是 visible_through。
        adjust：raw 原始价；split 只调拆股；total 调拆股和分红（用它算收益）。
        复权只用 visible_through 及以前的公司行为，visible_through 那天的系数是 1。
        split 和 total 下成交量按拆股反向调整，所以"价格 × 成交量"不受拆股影响。"""
        if adjust not in ("raw", "split", "total"):
            raise ValueError(f"adjust={adjust!r}: must be raw, split or total")
        vt = self.visible_through
        last = min(last, vt) if last else vt
        if bars is not None:
            first = self.session_offset(last, -(bars - 1)) if bars > 1 else last
        where, args = ["date <= ?", "known_date <= ?"], [last, vt]
        if first:
            where.append("date >= ?")
            args.append(first)
        if sids is not None:
            where.append("sid in (select unnest(?::integer[]))")
            args.append([int(s) for s in sids])
        need = list(dict.fromkeys(["sid", "date", *fields]))
        px = self.store.read("prices_daily", need, " and ".join(where) + " order by sid, date", args)
        if self.reviews is not None and len(px):
            px = _blank(px, self.reviews.verdicts("price"), [c for c in ("open", "high", "low", "close") if c in px])
        if adjust != "raw" and len(px):
            px = self._adjust(px, adjust)
        return px.set_index(["sid", "date"])[list(fields)]

    def price_matrix(self, field: str = "close", first: date | None = None, last: date | None = None,
                     adjust: Literal["raw", "split", "total"] = "total") -> pd.DataFrame:
        """宽表：行是 date（升序），列是 sid。"""
        long = self.prices(None, (field,), first, last, adjust=adjust)[field]
        return long.unstack("sid").sort_index()

    def _adjust(self, px: pd.DataFrame, adjust: str) -> pd.DataFrame:
        col = "total" if adjust == "total" else "split"
        ev = self._events()
        if ev.empty:
            return px
        px = px.sort_values("date", kind="stable")
        ahead = pd.merge_asof(px[["sid", "date"]], ev, on="date", by="sid", direction="forward",
                              allow_exact_matches=False)          # 每一行：它之后最近的一个事件带的"之后全部事件的乘积"
        vt = pd.DataFrame({"sid": px["sid"].unique().astype("int32")})
        vt["date"] = np.datetime64(self.visible_through, "ns")
        vt = pd.merge_asof(vt, ev, on="date", by="sid", direction="forward",
                           allow_exact_matches=False).set_index("sid")
        # 只用到 visible_through 为止的事件 = "之后全部事件的乘积" ÷ "visible_through 之后的事件的乘积"
        beyond = px["sid"].map(vt[col]).fillna(1.0).to_numpy()
        beyond_split = px["sid"].map(vt["split"]).fillna(1.0).to_numpy()
        factor = ahead[col].fillna(1.0).to_numpy() / beyond
        split_factor = ahead["split"].fillna(1.0).to_numpy() / beyond_split
        for c in ("open", "high", "low", "close"):
            if c in px:
                px[c] = px[c].to_numpy() * factor
        if "volume" in px:
            px["volume"] = px["volume"].to_numpy() / split_factor
        return px.sort_values(["sid", "date"], kind="stable")

    def _events(self) -> pd.DataFrame:
        """全部公司行为，每个 (sid, date) 一行，带"这一天起（含）之后全部事件的乘数之积"：列 total、split。
        拆股的乘数 = 1 / ratio。分红的乘数 = 1 − amount / 除息日前一个交易日的原始收盘价。
        乘数本身在事件发生时就定了，和时钟无关，所以整个 Store 只算一次。"""
        if self._shared.events is None:
            ev = self.store.sql("""
                with d as (
                    select d.sid, d.ex_date as date, 1 - d.amount / p.close as mult, 1.0 as split_mult
                    from dividends d asof join prices_daily p on d.sid = p.sid and d.ex_date > p.date
                ), s as (
                    select sid, date, 1 / ratio as mult, 1 / ratio as split_mult from splits where ratio > 0
                )
                select sid, date, product(mult) as mult, product(split_mult) as split_mult
                from (select * from d union all select * from s)
                where mult > 0 and mult is not null
                group by sid, date order by sid, date""")
            if len(ev):
                back = ev.iloc[::-1]
                ev["total"] = back.groupby("sid")["mult"].cumprod().iloc[::-1]
                ev["split"] = back.groupby("sid")["split_mult"].cumprod().iloc[::-1]
                ev = ev[["sid", "date", "total", "split"]].astype({"sid": "int32"}).sort_values("date", kind="stable")
            else:
                ev = pd.DataFrame({"sid": pd.Series(dtype="int32"), "date": pd.Series(dtype="datetime64[ns]"),
                                   "total": pd.Series(dtype="float64"), "split": pd.Series(dtype="float64")})
            self._shared.events = ev.reset_index(drop=True)
        return self._shared.events

    def market_cap(self, sids: Sequence[int] | None = None, on: date | None = None) -> pd.DataFrame:
        """每只证券在 on 当天或之前最近的一行市值（最多往前找 10 天）。on 默认是 visible_through。
        行索引 sid，列 market_cap、shares、date。"""
        vt = self.visible_through
        on = min(on, vt) if on else vt
        args = [on, on, CAP_MAX_AGE_DAYS, vt]
        only = ""
        if sids is not None:
            only = "and sid in (select unnest(?::integer[]))"
            args.append([int(s) for s in sids])
        cap = self.store.sql(f"""
            select sid, date, market_cap, shares from market_cap
            where date <= ? and date >= ?::date - ?::integer and known_date <= ? {only}
            order by sid, date""", args)
        if self.reviews is not None and len(cap):
            wrong = self.reviews.verdicts("cap")
            wrong = wrong[wrong["verdict"] == "wrong"]
            if len(wrong):
                bad = pd.MultiIndex.from_frame(wrong[["sid", "date"]].assign(date=pd.to_datetime(wrong["date"])))
                cap = cap[~pd.MultiIndex.from_frame(cap[["sid", "date"]]).isin(bad)]
        return cap.drop_duplicates("sid", keep="last").set_index("sid")[["market_cap", "shares", "date"]]

    # —— 财报 ——

    def statements(self, sids: Sequence[int] | None = None, freq: Literal["Q", "A"] = "Q", last: int = 8,
                   columns: Sequence[str] | None = None) -> pd.DataFrame:
        """每只证券最近 last 个财报期，每期取可见的最新版本。
        长表，按 (sid, q) 排序。列：sid、period_end、q（0 = 最近一期，1 = 上一期…）、version、fiscal_year、
        fiscal_period、known_date、accepted_at、known_imputed，加上 columns 指定的科目（默认全部）。"""
        items = list(columns) if columns is not None else STATEMENT_ITEMS
        cols = ", ".join(f'"{c}"' for c in ["sid", "period_end", "version", "fiscal_year", "fiscal_period",
                                            "known_date", "accepted_at", "known_imputed", *items])
        args = [freq, self.visible_through]
        only = ""
        if sids is not None:
            only = "and sid in (select unnest(?::integer[]))"
            args.append([int(s) for s in sids])
        args.append(last)
        return self.store.sql(f"""
            with visible as (
                select *, row_number() over (partition by sid, period_end order by version desc) as rn
                from statements where freq = ? and known_date <= ? {only}
            ), ranked as (
                select {cols}, (row_number() over (partition by sid order by period_end desc) - 1)::integer as q
                from visible where rn = 1
            )
            select * from ranked where q < ? order by sid, q""", args)

    def earnings(self, sids: Sequence[int] | None = None, first: date | None = None,
                 last: date | None = None) -> pd.DataFrame:
        """可见的财报公告，按 (sid, announce_date) 排序。first/last 作用在公告日上。"""
        return self._events_table("earnings", "announce_date", sids, first, last)

    def ratings(self, sids: Sequence[int] | None = None, first: date | None = None,
                last: date | None = None) -> pd.DataFrame:
        """可见的分析师评级变动，按 (sid, date) 排序。"""
        return self._events_table("ratings", "date", sids, first, last)

    def estimates(self, sids: Sequence[int] | None = None, on: date | None = None) -> pd.DataFrame:
        """on 那天可见的最新一份分析师预期：每个 (sid, freq, period_end) 取抓取日最晚的一行。on 默认 visible_through。"""
        vt = self.visible_through
        on = min(on, vt) if on else vt
        args = [on, vt]
        only = ""
        if sids is not None:
            only = "and sid in (select unnest(?::integer[]))"
            args.append([int(s) for s in sids])
        return self.store.sql(f"""
            select * exclude (rn) from (
                select *, row_number() over (partition by sid, freq, period_end order by date desc) as rn
                from estimates where date <= ? and known_date <= ? {only}
            ) where rn = 1 order by sid, freq, period_end""", args)

    def sectors(self, sids: Sequence[int] | None = None) -> pd.DataFrame:
        """每只证券当时的行业（可见的最新一行）。行索引 sid，列 sector、industry、date。"""
        args = [self.visible_through]
        only = ""
        if sids is not None:
            only = "and sid in (select unnest(?::integer[]))"
            args.append([int(s) for s in sids])
        return self.store.sql(f"""
            select sid, sector, industry, date from (
                select *, row_number() over (partition by sid order by date desc) as rn
                from sectors where known_date <= ? {only}
            ) where rn = 1 order by sid""", args).set_index("sid")

    def _events_table(self, table, date_col, sids, first, last) -> pd.DataFrame:
        where, args = [], []
        if first:
            where.append(f"{date_col} >= ?")
            args.append(first)
        if last:
            where.append(f"{date_col} <= ?")
            args.append(last)
        if sids is not None:
            where.append("sid in (select unnest(?::integer[]))")
            args.append([int(s) for s in sids])
        return self.table(table, where=(" and ".join(where) or "true"), params=args,
                          order=f"sid, {date_col}")

    # —— 因子表 ——

    def features(self, names: Sequence[str] | None = None, on: date | None = None,
                 grid: Literal["M", "D"] = "M", only_universe: bool = True) -> pd.DataFrame:
        """on 那个评级日的因子表，行索引 sid。on=None 取可见的最新一个评级日。
        names 只限制返回哪些因子列；基础列（symbol、company_id、price、market_cap、adv_60d、universe_rank、
        in_universe、stmt_age_days、date、grid、known_date）总是返回。那一天不在表里（或还不可见）：返回空表。
        names 里有表里没有的因子：KeyError。"""
        vt = self.visible_through
        if on is None:                         # 从最新的年份往前找，找到就停：只读（有正本时只下载）用到的那一年
            # 评级日可以比可知日期晚一年（1 月第一个评级日的行，前一年 12 月底就可知），所以从 vt 的下一年找起
            for year in sorted((p for p in self.store.partitions("features") if int(p) <= vt.year + 1), reverse=True):
                d = self.store.read("features", ["date"], "grid = ? and known_date <= ?", [grid, vt], partitions=[year])
                if not d.empty:
                    on = d["date"].max().date()
                    break
            if on is None:
                return TABLES["features"].empty().set_index("sid")
        where = "date = ? and grid = ? and known_date <= ?" + (" and in_universe" if only_universe else "")
        f = self.store.read("features", where=where + " order by sid", params=[on, grid, vt],
                            partitions=[str(on.year)]).set_index("sid")
        if names is not None:
            missing = [n for n in names if n not in f.columns]
            if missing:
                raise KeyError(f"These factors are not in the features table: {missing}")
            f = f[[c for c in FEATURE_BASE if c != "sid"] + list(names)]
        return f

    # —— 通用 ——

    def mine(self, name: str, columns: Sequence[str] | None = None, sids: Sequence[int] | None = None) -> pd.DataFrame:
        """自己放在 data/mine/<name>.parquet 的表（quantlab/data/mine.py），只返回当时已经知道的行：
        有 known_date 列看它，没有就看 date（当天收盘以后才知道，和价格一样），都要 <= visible_through。
        columns：只要这几列（date、sid、known_date 总会带上）；sids：只要这些证券（表里要有 sid 列）。
        文件没变就用内存里的，改了自动重读。"""
        from . import mine as mine_mod
        p = mine_mod.path(name, self.store.root)
        if not p.is_file():
            have = [t["name"] for t in mine_mod.names(self.store.root)]
            raise FileNotFoundError(f"data/mine/ has no {name} (it has: {have or 'no tables yet'}). "
                                    "Write it first with quantlab.data.mine.save")
        stamp = p.stat().st_mtime
        hit = self._shared.mine.get(name)
        if hit is None or hit[0] != stamp:
            hit = (stamp, mine_mod.check(pd.read_parquet(p)))
            self._shared.mine[name] = hit
        df = hit[1]
        gate = df["known_date"] if "known_date" in df.columns else df["date"]
        out = df[gate <= pd.Timestamp(self.visible_through)]
        if sids is not None:
            if "sid" not in out.columns:
                raise KeyError(f"{name} has no sid column, so it cannot be read by security")
            out = out[out["sid"].isin([int(s) for s in sids])]
        if columns is not None:
            keep = [c for c in ("date", "sid", "known_date") if c in out.columns]
            out = out[list(dict.fromkeys([*keep, *columns]))]
        return out.reset_index(drop=True)

    def table(self, name: str, columns: Sequence[str] | None = None, where: str | None = None,
              params: Sequence | None = None, order: str | None = None) -> pd.DataFrame:
        """读任意一张对算法可见的表，自动加上 known_date <= visible_through。
        读 visible=False 的表（比如 delistings）抛 NotVisible。calendar 没有 known_date，按日期过滤。"""
        if name not in TABLES:
            raise KeyError(f"No such table: {name}")
        spec = TABLES[name]
        if not spec.visible:
            raise NotVisible(f"{name} is only for evaluation and simulation, it cannot be read through DataPortal")
        gate = "known_date <= ?" if "known_date" in spec.columns else "date <= ?"
        cond = f"({where}) and {gate}" if where else gate
        if order:
            cond += f" order by {order}"
        return self.store.read(name, columns, cond, [*(params or []), self.visible_through])


def _blank(px: pd.DataFrame, verdicts: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """把人工判为"错"的价格置空。"""
    wrong = verdicts[verdicts["verdict"] == "wrong"]
    if wrong.empty or not cols:
        return px
    bad = pd.MultiIndex.from_frame(wrong[["sid", "date"]].assign(date=pd.to_datetime(wrong["date"])))
    hit = pd.MultiIndex.from_frame(px[["sid", "date"]]).isin(bad)
    if hit.any():
        px.loc[hit, cols] = np.nan
    return px
