"""假数据（契约 K17）。所有里程碑的测试、M6 的本地开发都用它。

make_store 生成一个符合 quantlab/contracts/schemas.py 的数据目录：真实的纽交所日历，几十家随机生成的公司，
再把 quantlab/testing/cases.py 里列的特殊情况一个个安排进去。同样的参数永远生成同样的数据。

数值都是编的，只求"像"到能让上层的代码路径都走到：价格是带共同市场因子的随机游走，财报有增长、季节性和
各家不同的利润率。不要拿它验证任何研究结论。

两家公司的财报不是美元（cases.FOREIGN 一直用加元，cases.CURRENCY_SWITCH 2021 年底以前用欧元），所以还有一张
汇率表 fx_daily（加元、欧元，每个交易日一个数）。

with_features=True 时还会建一张 features 表。那里的股票池规则和三个因子是**简化的占位实现**，只为让
M3、M4、M5 在 M2 做完之前有东西可读；真正的定义在 M2（quantlab/factors/）。
"""
import json
import warnings
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

from quantlab.contracts import grades as contract
from quantlab.contracts.payload import payload_hash, to_text
from quantlab.contracts.schemas import STATEMENT_ITEMS
from quantlab.data import calendar as cal
from quantlab.data.store import Store

from . import cases as K

ETFS = {K.SPY: "SPY", K.RSP: "RSP", K.IWM: "IWM", K.QQQ: "QQQ"}
SECTORS = [("Technology", "Software"), ("Healthcare", "Biotechnology"), ("Financial Services", "Banks"),
           ("Industrials", "Machinery"), ("Consumer Cyclical", "Retail"), ("Energy", "Oil & Gas")]
UNIVERSE = "us_top3000_adv1m"
MIN_COMPANIES = 20


def make_store(root: Path, *, companies: int = 80, first: date = date(2019, 1, 2), last: date = date(2024, 12, 31),
               seed: int = 0, with_features: bool = True) -> Store:
    """在 root 下生成一个假的数据目录，返回打开的 Store。"""
    if companies < MIN_COMPANIES:
        raise ValueError(f"至少要 {MIN_COMPANIES} 家公司，才放得下全部特殊情况")
    world = _World(companies, first, last, seed)
    store = Store.init(root)
    txn = store.begin("假数据")
    for table, frame in world.tables().items():
        txn.write(table, frame)
    txn.commit()
    store = Store(root)
    if with_features:
        txn = store.begin("假数据：占位的因子表")
        txn.write("features", world.features())
        txn.commit()
        store = Store(root)
    return store


class _World:
    """一次生成的全部中间结果。价格、成交量、市值都是"交易日 × 证券"的矩阵，列的顺序是 self.sids。"""

    def __init__(self, companies, first, last, seed):
        self.rng = np.random.default_rng(seed)
        self.seed = seed
        self.days = pd.DatetimeIndex(cal.sessions_between(first, last))
        # 数据开始之前的交易日也要：早年财报的 known_date 落在那里（它们在数据的第一天就已经可知）
        self.all_days = pd.DatetimeIndex(cal.sessions_between(date(2016, 1, 4), last))
        self.sids = np.arange(1, 5 + companies)
        self.n, self.m = len(self.days), len(self.sids)
        self._securities()
        self._prices()
        self._statements()
        self._fx()

    # —— 小工具 ——

    def col(self, sid) -> int:
        return int(sid) - 1

    def on_or_after(self, d) -> pd.Timestamp:
        """d 当天或之后的第一个交易日（数据范围内）。"""
        return self.days[min(self.days.searchsorted(pd.Timestamp(d)), self.n - 1)]

    def known_session(self, accepted_at: datetime) -> pd.Timestamp | None:
        """接收时间之后的第一个收盘：16:00 以前接收的是当天（是交易日的话），之后的顺延到下一个交易日。
        超出数据范围返回 None（这份财报在数据的最后一天还没公布）。"""
        day = pd.Timestamp(accepted_at.date())
        if accepted_at.time() >= time(16, 0):
            day += pd.Timedelta(days=1)
        i = self.all_days.searchsorted(day)
        return self.all_days[i] if i < len(self.all_days) else None

    # —— 证券 ——

    def _securities(self):
        rng, rows = self.rng, []
        for sid in self.sids:
            sid = int(sid)
            if sid in ETFS:
                rows.append({"sid": sid, "pub": ETFS[sid], "fmp": ETFS[sid], "name": f"{ETFS[sid]} ETF",
                             "security_type": "etf", "cik": None, "share_class": None, "is_adr": False,
                             "exchange": "NYSE Arca"})
                continue
            sym = f"C{sid:03d}"
            rows.append({"sid": sid, "pub": sym, "fmp": sym, "name": f"公司 {sid}", "security_type": "common",
                         "cik": f"{1000000 + sid:010d}", "share_class": None, "is_adr": False,
                         "exchange": "NASDAQ" if rng.random() < 0.5 else "NYSE"})
        s = pd.DataFrame(rows).set_index("sid")
        s.loc[K.CLASS_A, ["pub", "fmp", "share_class"]] = ["XYZ.A", "XYZ-A", "A"]
        s.loc[K.CLASS_B, ["pub", "fmp", "share_class", "cik"]] = ["XYZ.B", "XYZ-B", "B", s.at[K.CLASS_A, "cik"]]
        s.loc[K.RENAMED, ["pub", "fmp"]] = ["NEWN", "NEWN"]
        s.loc[K.ADR, "is_adr"] = True
        s.loc[K.PENNY, "cik"] = None
        s["company_id"] = [c if c else f"S{sid}" for sid, c in s["cik"].items()]
        pick = rng.integers(0, len(SECTORS), self.m)
        s["sector"] = [None if sid in ETFS else SECTORS[k][0] for sid, k in zip(s.index, pick, strict=True)]
        s["industry"] = [None if sid in ETFS else SECTORS[k][1] for sid, k in zip(s.index, pick, strict=True)]
        self.sec = s

    # —— 价格、成交量、市值 ——

    def _prices(self):
        rng, n, m = self.rng, self.n, self.m
        market = rng.normal(0.0004, 0.010, n)
        beta = rng.uniform(0.6, 1.4, m)
        noise = rng.normal(0, 0.016, (n, m))
        p0 = np.exp(rng.uniform(np.log(8), np.log(300), m))
        cap0 = np.exp(rng.uniform(np.log(4e8), np.log(2e11), m))
        turnover = rng.uniform(0.002, 0.008, m)
        for sid in ETFS:                                    # ETF：贴着市场走，成交很活跃
            j = self.col(sid)
            beta[j], noise[:, j], p0[j], cap0[j], turnover[j] = 1.0, rng.normal(0, 0.001, n), 250.0 + 40 * sid, 2e11, 0.01
        ret = market[:, None] * beta[None, :] + noise
        ret[0, :] = 0.0

        j = self.col(K.PENNY)
        p0[j], cap0[j] = 0.5, 6e8
        ret[:, j] = rng.normal(0, 0.004, n)
        j = self.col(K.REVERSE_SPLIT)
        p0[j], cap0[j] = 0.6, 8e8
        ret[:, j] = rng.normal(0.0002, 0.006, n)
        p0[self.col(K.SPLIT_4_FOR_1)] = 480.0
        j = self.col(K.ILLIQUID)
        cap0[j], turnover[j] = 3e10, 1e-5                   # 一天成交约 $30 万
        cap0[self.col(K.CLASS_A)], cap0[self.col(K.CLASS_B)] = 2e10, 2e10
        turnover[self.col(K.CLASS_A)], turnover[self.col(K.CLASS_B)] = 0.001, 0.006

        close = p0[None, :] * np.cumprod(1 + ret, axis=0)   # 先当作没有拆股的连续价格
        for sid in (K.PENNY, K.REVERSE_SPLIT):              # 这两只一直在 $1 以下
            close[:, self.col(sid)] = np.clip(close[:, self.col(sid)], 0.2, 0.95)
        shares = np.tile(cap0 / p0, (n, 1))

        self.split_rows = []
        for sid, when, ratio in ((K.SPLIT_4_FOR_1, K.SPLIT_DATE, 4.0), (K.REVERSE_SPLIT, K.REVERSE_SPLIT_DATE, 0.1)):
            j, day = self.col(sid), self.on_or_after(when)
            after = self.days >= day
            close[after, j] /= ratio                        # 原始价在拆股日跳变
            shares[after, j] *= ratio
            self.split_rows.append({"sid": sid, "date": day, "ratio": ratio, "known_date": day})

        volume = shares * turnover[None, :] * np.exp(rng.normal(0, 0.5, (n, m)))
        open_ = np.vstack([close[:1], close[:-1]]) * (1 + rng.normal(0, 0.003, (n, m)))
        open_[0] = close[0]                                 # 拆股日的开盘价也该在新的价位上
        for row in self.split_rows:
            j, i = self.col(row["sid"]), self.days.get_loc(row["date"])
            open_[i, j] = close[i, j] * (1 + rng.normal(0, 0.003))
        high = np.maximum(open_, close) * (1 + np.abs(rng.normal(0, 0.004, (n, m))))
        low = np.minimum(open_, close) * (1 - np.abs(rng.normal(0, 0.004, (n, m))))

        alive = np.ones((n, m), dtype=bool)                 # 这只证券这一天有没有交易
        alive[self.days > pd.Timestamp(K.DELIST_DATE), self.col(K.DELISTED)] = False
        alive[self.days < pd.Timestamp(K.IPO_DATE), self.col(K.IPO)] = False
        self.close, self.open, self.high, self.low = close, open_, high, low
        self.volume, self.shares, self.alive = volume, shares, alive
        self.cap = close * shares

        self.dividend_rows = []
        for sid, rate in ((K.SPY, 0.004), (K.QQQ, 0.002), (K.DIVIDEND_PAYER, 0.006)):
            j = self.col(sid)
            for year in range(self.days[0].year, self.days[-1].year + 1):
                for month in (3, 6, 9, 12):
                    i = self.days.searchsorted(pd.Timestamp(year, month, 15))
                    if 0 < i < n:
                        self.dividend_rows.append({"sid": sid, "ex_date": self.days[i], "known_date": self.days[i],
                                                   "amount": round(float(close[i - 1, j]) * rate, 4)})

    # —— 财报 ——

    def _statements(self):
        rng, rows = self.rng, []
        ends = pd.date_range("2016-12-31", self.days[-1], freq="QE")
        for sid in self.sids:
            sid = int(sid)
            if sid in ETFS or sid == K.NO_STATEMENTS:
                continue
            j = self.col(sid)
            cap0 = float(self.cap[0, j])
            rev0 = cap0 / rng.uniform(6, 30)                # 单季度收入
            growth = rng.uniform(-0.01, 0.04)
            gm, om = rng.uniform(0.3, 0.7), rng.uniform(0.04, 0.3)
            ka, kd, ke = rng.uniform(0.8, 2.5), rng.uniform(0.0, 0.4), rng.uniform(0.2, 0.6)
            if sid == K.NEGATIVE_CAPITAL:
                kd, ke = 0.1, -0.3
            season = rng.uniform(0.9, 1.1, 4)
            for t, end in enumerate(ends):
                if sid == K.IPO and end < pd.Timestamp("2022-09-30"):
                    continue
                rev = rev0 * (1 + growth) ** t * season[t % 4] * rng.uniform(0.96, 1.04)
                gross = rev * gm
                op = rev * om * rng.uniform(0.8, 1.2)
                rd = rev * 0.05
                interest = rev * 0.01 * kd
                pretax = op - interest
                tax = pretax * 0.21
                ni = pretax - tax
                dep, sbc = rev * 0.03, rev * 0.02
                assets = 4 * rev * ka
                debt, equity = assets * kd, assets * ke
                shares = float(self.shares[min(self.days.searchsorted(end), self.n - 1), j])
                cfo = ni + dep + sbc
                capex = -rev * 0.06
                accepted = datetime.combine(end.date() + timedelta(days=int(rng.integers(25, 46))),
                                            time(16, 30) if rng.random() < 0.7 else time(8, 5))
                imputed = False
                if sid == K.LATE_FILER and end.date() == K.LATE_PERIOD:
                    accepted = datetime(2023, 4, 5, 16, 30)
                if sid == K.PLACEHOLDER and end.date() == K.PLACEHOLDER_PERIOD:
                    accepted, imputed = datetime.combine(end.date() + timedelta(days=45), time(0, 0)), True
                rows.append({
                    "sid": sid, "freq": "Q", "period_end": end, "version": 1, "fiscal_year": end.year,
                    "fiscal_period": f"Q{end.quarter}", "currency": "USD", "accepted_at": accepted,
                    "known_date": self.known_session(accepted), "known_imputed": imputed,
                    "revenue": rev, "cost_of_revenue": rev - gross, "gross_profit": gross, "operating_income": op,
                    "pretax_income": pretax, "income_tax": tax, "net_income": ni, "ebitda": op + dep,
                    "interest_expense": interest, "rd_expense": rd, "sga_expense": gross - op - rd,
                    "eps_diluted": ni / shares, "shares_diluted": shares,
                    "total_assets": assets, "total_current_assets": assets * 0.4, "cash_and_equivalents": assets * 0.1,
                    "receivables": assets * 0.1, "inventory": assets * 0.08, "goodwill_intangibles": assets * 0.15,
                    "total_liabilities": assets - equity, "total_current_liabilities": assets * 0.25,
                    "short_term_debt": debt * 0.2, "long_term_debt": debt * 0.8, "total_debt": debt,
                    "total_equity": equity, "minority_interest": 0.0, "retained_earnings": equity * 0.5,
                    "cfo": cfo, "capex": capex, "fcf": cfo + capex, "depreciation": dep, "stock_comp": sbc,
                    "dividends_paid": -0.3 * ni if sid == K.DIVIDEND_PAYER else 0.0, "buybacks": -0.1 * ni,
                })
        q = pd.DataFrame(rows)
        q = q[q["known_date"].notna()].reset_index(drop=True)      # 数据最后一天还没公布的不要
        q.loc[q["sid"] == K.FOREIGN, "currency"] = "CAD"           # 金额照样生成，当作加元
        q.loc[(q["sid"] == K.CURRENCY_SWITCH) & (q["period_end"] < pd.Timestamp(K.SWITCH_PERIOD)), "currency"] = "EUR"

        flows = ["revenue", "cost_of_revenue", "gross_profit", "operating_income", "pretax_income", "income_tax",
                 "net_income", "ebitda", "interest_expense", "rd_expense", "sga_expense", "eps_diluted",
                 "cfo", "capex", "fcf", "depreciation", "stock_comp", "dividends_paid", "buybacks"]
        stocks = [c for c in STATEMENT_ITEMS if c not in flows]
        annual = []
        for (_sid, _year), g in q.groupby(["sid", "fiscal_year"]):
            if len(g) == 4:                                 # 四个季度齐了才有年报
                last = g.sort_values("period_end").iloc[-1]
                annual.append({**last[["sid", "period_end", "version", "fiscal_year", "currency", "accepted_at",
                                       "known_date", "known_imputed"]].to_dict(),
                               "freq": "A", "fiscal_period": "FY", **g[flows].sum().to_dict(),
                               **last[stocks].to_dict()})

        restated = q[(q["sid"] == K.RESTATED) & (q["period_end"] == pd.Timestamp(K.RESTATED_PERIOD))].copy()
        restated["version"] = 2
        restated["net_income"] *= 0.8
        restated["eps_diluted"] *= 0.8
        restated["known_date"] = self.on_or_after(K.RESTATED_KNOWN)
        self.statements = pd.concat([q, pd.DataFrame(annual), restated], ignore_index=True)

    # —— 汇率 ——

    def _fx(self):
        """K.FX_CURRENCIES 每个交易日一个汇率（1 单位值多少美元）：带一点波动的随机游走。
        用单独的随机数，不动 self.rng 的序列：加汇率之前的数据一个数都不变。"""
        rng = np.random.default_rng(self.seed + 7919)
        start, vol = {"CAD": 0.76, "EUR": 1.15}, {"CAD": 0.004, "EUR": 0.005}
        self.fx = {}
        for cur in K.FX_CURRENCIES:
            steps = rng.normal(0, vol[cur], self.n)
            steps[0] = 0.0
            self.fx[cur] = np.round(start[cur] * np.exp(np.cumsum(steps)), 6)

    # —— 全部 core 表 ——

    def tables(self) -> dict[str, pd.DataFrame]:
        rng, days, sec = self.rng, self.days, self.sec
        rows, cols = np.nonzero(self.alive)
        prices = pd.DataFrame({"sid": self.sids[cols], "date": days[rows], "open": self.open[rows, cols],
                               "high": self.high[rows, cols], "low": self.low[rows, cols],
                               "close": self.close[rows, cols], "volume": np.round(self.volume[rows, cols]),
                               "known_date": days[rows]})
        caps = pd.DataFrame({"sid": self.sids[cols], "date": days[rows], "market_cap": self.cap[rows, cols],
                             "shares": self.shares[rows, cols], "known_date": days[rows]})
        first = {int(s): days[self.alive[:, self.col(s)].argmax()] for s in self.sids}
        delist_day = self.on_or_after(K.DELIST_DATE)
        if delist_day > pd.Timestamp(K.DELIST_DATE):
            delist_day = days[days.searchsorted(pd.Timestamp(K.DELIST_DATE)) - 1]

        securities = pd.DataFrame({
            "sid": sec.index, "company_id": sec["company_id"], "name": sec["name"], "exchange": sec["exchange"],
            "security_type": sec["security_type"], "is_adr": sec["is_adr"], "share_class": sec["share_class"],
            "cik": sec["cik"], "first_date": [first[s] for s in sec.index],
            "last_date": [delist_day if s == K.DELISTED else None for s in sec.index],
            "known_date": [first[s] for s in sec.index]})

        symbols = []
        rename_day = self.on_or_after(K.RENAME_DATE)
        for sid, r in sec.iterrows():
            if sid == K.RENAMED:
                before = days[days.get_loc(rename_day) - 1]
                symbols.append({"sid": sid, "start_date": first[sid], "end_date": before, "symbol_fmp": K.OLD_SYMBOL,
                                "symbol_pub": K.OLD_SYMBOL, "known_date": first[sid]})
                symbols.append({"sid": sid, "start_date": rename_day, "end_date": None, "symbol_fmp": r["fmp"],
                                "symbol_pub": r["pub"], "known_date": rename_day})
            else:
                symbols.append({"sid": sid, "start_date": first[sid], "end_date": None, "symbol_fmp": r["fmp"],
                                "symbol_pub": r["pub"], "known_date": first[sid]})

        sectors = pd.DataFrame({"sid": sec.index, "date": [first[s] for s in sec.index], "sector": sec["sector"],
                                "industry": sec["industry"], "known_date": [first[s] for s in sec.index]})
        sectors = sectors[sectors["sector"].notna()]

        q = self.statements[(self.statements["freq"] == "Q") & (self.statements["version"] == 1)]
        announce = pd.to_datetime(q["accepted_at"]).dt.normalize()
        every = self.all_days
        idx = np.minimum(every.searchsorted(announce) + 2, len(every))        # 公告日后第 2 个交易日
        earnings = pd.DataFrame({
            "sid": q["sid"].to_numpy(), "announce_date": announce.to_numpy(), "period_end": q["period_end"].to_numpy(),
            "when": np.where(pd.to_datetime(q["accepted_at"]).dt.hour >= 16, "amc", "bmo"),
            "eps_actual": q["eps_diluted"].to_numpy(),
            "eps_estimate": q["eps_diluted"].to_numpy() * rng.uniform(0.9, 1.1, len(q)),
            "revenue_actual": q["revenue"].to_numpy(),
            "revenue_estimate": q["revenue"].to_numpy() * rng.uniform(0.97, 1.03, len(q)),
            "known_idx": idx})
        earnings = earnings[earnings["known_idx"] < len(every)]
        earnings["known_date"] = every[earnings.pop("known_idx").to_numpy()]
        earnings = earnings.drop_duplicates(["sid", "announce_date"])

        snap = pd.to_datetime(q["period_end"]) - pd.Timedelta(days=30)        # 每期结束前 30 天的一份预期
        ok = (snap >= days[0]).to_numpy()
        snap_days = days[np.minimum(days.searchsorted(snap[ok]), self.n - 1)]
        estimates = pd.DataFrame({
            "sid": q["sid"].to_numpy()[ok], "date": snap_days, "freq": "Q", "period_end": q["period_end"].to_numpy()[ok],
            "eps_avg": q["eps_diluted"].to_numpy()[ok] * rng.uniform(0.9, 1.1, ok.sum()),
            "eps_high": q["eps_diluted"].to_numpy()[ok] * 1.2, "eps_low": q["eps_diluted"].to_numpy()[ok] * 0.8,
            "revenue_avg": q["revenue"].to_numpy()[ok] * rng.uniform(0.97, 1.03, ok.sum()),
            "n_analysts": rng.integers(3, 25, ok.sum()), "known_date": snap_days})

        companies = [int(s) for s in self.sids if s not in ETFS]
        picks = rng.choice(companies, 40)
        rating_days = days[rng.integers(0, self.n, 40)]
        ratings = pd.DataFrame({"sid": picks, "date": rating_days, "firm": [f"机构{k % 7}" for k in range(40)],
                                "action": rng.choice(["upgrade", "downgrade", "maintain"], 40),
                                "from_grade": rng.choice(["Buy", "Hold", "Sell"], 40),
                                "to_grade": rng.choice(["Buy", "Hold", "Sell"], 40), "known_date": rating_days})
        ratings = ratings[[self.alive[days.get_loc(d), self.col(s)] for s, d in zip(ratings["sid"], ratings["date"], strict=True)]]
        ratings = ratings.drop_duplicates(["sid", "date", "firm"])

        return {
            "calendar": pd.DataFrame({"date": days, "is_half_day": [cal.is_half_day(d.date()) for d in days]}),
            "securities": securities, "symbols": pd.DataFrame(symbols), "sectors": sectors,
            "prices_daily": prices, "splits": pd.DataFrame(self.split_rows),
            "dividends": pd.DataFrame(self.dividend_rows),
            "delistings": pd.DataFrame([{"sid": K.DELISTED, "last_date": delist_day, "kind": "acquired",
                                         "known_date": delist_day}]),
            "market_cap": caps, "statements": self.statements, "earnings": earnings, "estimates": estimates,
            "ratings": ratings,
            "fx_daily": pd.DataFrame({"currency": np.repeat(list(self.fx), self.n), "date": np.tile(days, len(self.fx)),
                                      "usd_per_unit": np.concatenate(list(self.fx.values())),
                                      "known_date": np.tile(days, len(self.fx))}),
        }

    # —— 占位的因子表 ——

    def grading_days(self) -> tuple[list[pd.Timestamp], list[pd.Timestamp]]:
        """(月度网格, 每日网格)。月度：2020 年起每月第一个交易日。每日：最后 30 个交易日。
        两个网格都包含数据最后一天之后的下一个交易日，这样"给明天评级"有因子可读。"""
        month_first = pd.Series(self.days, index=self.days).groupby([self.days.year, self.days.month]).first()
        monthly = [d for d in month_first if d >= pd.Timestamp("2020-01-01")]
        tomorrow = pd.Timestamp(cal.next_session(self.days[-1].date()))
        daily = list(self.days[-30:]) + [tomorrow]
        if tomorrow.month != self.days[-1].month:
            monthly.append(tomorrow)
        return monthly, daily

    def features(self) -> pd.DataFrame:
        monthly, daily = self.grading_days()
        frames = [self._features_on(d, "M") for d in monthly] + [self._features_on(d, "D") for d in daily]
        return pd.concat(frames, ignore_index=True)

    def _features_on(self, day: pd.Timestamp, grid: str) -> pd.DataFrame:
        """评级日 day 的因子表：只用 day 之前（不含）的数据。简化的规则，见模块说明。"""
        i = self.days.searchsorted(day) - 1                 # 最后一个可见的交易日
        last = self.days[i]
        lo = max(0, i - 59)
        dv = np.where(self.alive[lo:i + 1], self.close[lo:i + 1] * self.volume[lo:i + 1], np.nan)
        traded = np.sum(~np.isnan(dv), axis=0)
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", RuntimeWarning)       # 整列都是空值的证券（还没上市、已经退市）
            adv = np.where(traded >= 20, np.nanmedian(dv, axis=0), np.nan)
        x = self.sec[["pub", "company_id", "security_type", "is_adr"]].copy()
        x["price"], x["market_cap"], x["adv_60d"] = self.close[i], self.cap[i], adv
        x["alive"], x["dv_last"] = self.alive[i], self.close[i] * self.volume[i]
        x.loc[K.RENAMED, "pub"] = K.OLD_SYMBOL if last < self.on_or_after(K.RENAME_DATE) else "NEWN"
        x = x[(x["security_type"] == "common") & ~x["is_adr"] & x["alive"]]
        x["_liq"] = x["adv_60d"].fillna(x["dv_last"])
        x = x.sort_values(["_liq", "pub"], ascending=[False, True]).drop_duplicates("company_id").sort_index()
        ok = (x["price"] >= 1.0) & (x["market_cap"] > 0)
        x["universe_rank"] = x.loc[ok, "market_cap"].rank(ascending=False, method="first").astype("Int32")
        x["in_universe"] = (x["universe_rank"] <= 3000).fillna(False) & (x["adv_60d"] >= 1e6)

        st = self.statements
        st = st[(st["freq"] == "Q") & (st["known_date"] <= last)].sort_values("version")
        st = st.drop_duplicates(["sid", "period_end"], keep="last").sort_values(["sid", "period_end"], ascending=[True, False])
        st = st.assign(q=st.groupby("sid").cumcount())
        st = st[st["q"] < 8]
        # 金额一律按评级日前一个交易日的汇率换成美元（M2 文档 11.1 节）：单一币种公司的比率不变
        rate = st["currency"].map({cur: float(path[i]) for cur, path in self.fx.items()}).fillna(1.0)
        st = st.assign(**{c: st[c] * rate for c in ("operating_income", "net_income", "total_debt", "total_equity")})
        q0 = st[st["q"] == 0].set_index("sid")
        ttm = st[st["q"] < 4].groupby("sid")[["operating_income", "net_income"]].sum(min_count=4)
        ni = st.pivot(index="sid", columns="q", values="net_income")
        age = (day - pd.to_datetime(q0["period_end"])).dt.days.reindex(x.index)
        fresh = age <= 200
        invested = (q0["total_debt"] + q0["total_equity"]).reindex(x.index)
        x["roic"] = (ttm["operating_income"].reindex(x.index) / invested.where(invested > 0)).where(fresh)
        x["earnings_yield"] = (ttm["net_income"].reindex(x.index) / x["market_cap"]).where(fresh)
        stability = -(ni.std(axis=1, ddof=1) / ni.abs().mean(axis=1)).where(ni.notna().sum(axis=1) >= 6)
        x["profit_stability"] = stability.reindex(x.index).where(fresh)
        x["stmt_age_days"] = age.astype("Int32")
        return pd.DataFrame({
            "sid": x.index, "date": day, "grid": grid, "symbol": x["pub"].to_numpy(),
            "company_id": x["company_id"].to_numpy(), "price": x["price"].to_numpy(),
            "market_cap": x["market_cap"].to_numpy(), "adv_60d": x["adv_60d"].to_numpy(),
            "universe_rank": x["universe_rank"].to_numpy(), "in_universe": x["in_universe"].to_numpy(),
            "stmt_age_days": x["stmt_age_days"].to_numpy(), "known_date": last,
            "roic": x["roic"].to_numpy(), "earnings_yield": x["earnings_yield"].to_numpy(),
            "profit_stability": x["profit_stability"].to_numpy()})


# —— 假的评级内容、回测目录、数据库记录 ——


def fake_payload(store: Store, as_of: date, model_version: str = "v4", role: str | None = None,
                 factor: str = "roic", grid: str = "D") -> dict:
    """用假数据的 features 表生成一天的评级内容（schema 2）：按一个因子打分，走真的 grades.py。
    features 里没有这一天时抛 KeyError。"""
    x = store.read("features", where="date = ? and grid = ? and in_universe", params=[as_of, grid])
    if x.empty:
        raise KeyError(f"假数据的 features 表里没有 {as_of}（grid={grid}）")
    scores = pd.Series(x[factor].to_numpy(), index=x["symbol"])
    graded = contract.assign(scores, schema=2)
    reasons = {t: "missing_data" for t in scores.index[scores.isna()]}
    data_through = pd.Timestamp(x["known_date"].iloc[0]).date()
    return contract.payload(as_of, data_through, model_version, UNIVERSE, list(scores.index), graded, reasons,
                            generated_at=datetime(2025, 1, 1, 0, 0), schema=2, role=role)


def make_runs(store: Store, n: int = 3) -> list[str]:
    """造几个符合契约 K12 的回测目录（<root>/runs/<run_id>/），返回它们的 run_id。
    前 n-1 个是跑完的，最后一个是失败的。评级内容来自 fake_payload，评估结果的数字是编的。"""
    days = store.sql("select distinct date from features where grid = 'M' order by date")["date"]
    rng = np.random.default_rng(1)
    out = []
    for k in range(n):
        run_id = f"2025010{k + 1}T120000-{k:06x}"
        failed = n > 1 and k == n - 1
        run_dir = store.root / "runs" / run_id
        (run_dir / "grades").mkdir(parents=True, exist_ok=True)
        (run_dir / "charts").mkdir(exist_ok=True)
        factor = ["roic", "earnings_yield", "profit_stability"][k % 3]
        used = days if not failed else days[:5]
        monthly = []
        for d in used:
            body = fake_payload(store, d.date(), f"t{k + 1}", factor=factor, grid="M")
            (run_dir / "grades" / f"{d.date()}.json").write_text(to_text(body))
            base = float(rng.uniform(38, 50))
            hit = {g: base + float(rng.normal(3 - 1.5 * i, 2.0)) for i, g in enumerate("SABCD")}
            monthly.append({"date": str(d.date()), "base": round(base, 2), **{g: round(v, 2) for g, v in hit.items()},
                            "main": round(hit["S"] - base, 2), "s_d": round(hit["S"] - hit["D"], 2),
                            "n": sum(body["counts"][g] for g in "SABCD"), "changed": round(float(rng.uniform(5, 15)), 1)})
        m = pd.DataFrame(monthly)
        run = {"run_id": run_id, "kind": "backtest", "name": "grades_long", "params": {"model": f"t{k + 1}"},
               "start": str(used.iloc[0].date()), "end": str(used.iloc[-1].date()), "code_version": "fixture",
               "data_version": store.version, "where": "local", "status": "failed" if failed else "completed",
               "started_at": f"2025-01-0{k + 1}T12:00:00Z", "finished_at": f"2025-01-0{k + 1}T12:03:20Z",
               "statistics": {"评级日": str(len(used)), "用时": "200 秒"},
               "error": "RuntimeError('假数据：这次回测是故意失败的')" if failed else None}
        (run_dir / "run.json").write_text(json.dumps(run, ensure_ascii=False, indent=1))
        (run_dir / "log.txt").write_text("".join(f"{d.date()} 09:00:00 [LOG] 评级 {d.date()}\n" for d in used)
                                         + ("2020-05-01 09:00:00 [ERROR] 假数据：这次回测是故意失败的\n" if failed else ""))
        (run_dir / "charts" / "评级数量.json").write_text(json.dumps(
            {"series": {"已评级": [[r["date"], r["n"]] for r in monthly]}}, ensure_ascii=False))
        if not failed:
            years = pd.to_datetime(m["date"]).dt.year
            main, t = float(m["main"].mean()), float(m["main"].mean() / (m["main"].std(ddof=1) / np.sqrt(len(m))))
            early, late = m.loc[years <= 2020, "main"].mean(), m.loc[years >= 2021, "main"].mean()
            checks = {"main>0,t>=2": bool(main > 0 and t >= 2), "两段都>0": bool(early > 0 and late > 0),
                      "ex_s_t>-2": True, "changed<25": bool(m["changed"].mean() < 25)}
            evaluation = {"horizon": 12, "grid": "M", "summary": {
                "main": round(main, 2), "main_t": round(t, 2), "main_2008_2020": round(float(early), 2),
                "main_2021": round(float(late), 2), "s_d": round(float(m["s_d"].mean()), 2), "s_d_t": round(t * 1.1, 2),
                "ex_s_t": 1.2, "changed": round(float(m["changed"].mean()), 1), "coverage": 85.0,
                "passed": all(checks.values()), "checks": checks},
                "monthly": monthly,
                "yearly": [{"year": int(y), "main": round(float(g["main"].mean()), 2), "s_d": round(float(g["s_d"].mean()), 2)}
                           for y, g in m.groupby(years)]}
            (run_dir / "evaluation.json").write_text(json.dumps(evaluation, ensure_ascii=False))
        out.append(run_id)
    return out


def seed_database(conn, store: Store | None = None, days: int = 30) -> dict:
    """往一个迁移好的空库里造记录：模型 v4（主）和 v5（影子）、最近 days 个评级日已发布的评级、几条失败的
    运行记录，以及（表存在的话）实验登记。库里已经有模型时不做事。返回 {"days": [...], "runs": n}。

    直接写表，不调别的里程碑的代码。M4 的迁移（010）跑没跑过都能用。store 默认现造一个小的假数据目录。"""
    if conn.execute("select 1 from grades_models limit 1").fetchone():
        return {"days": [], "runs": 0}
    if store is None:
        import tempfile
        store = make_store(Path(tempfile.mkdtemp(prefix="quantlab-seed-")), companies=40)
    grid = store.sql("select distinct date from features where grid = 'D' order by date")["date"]
    grid = [d.date() for d in grid][-days:]
    has_product = _has_column(conn, "grades_models", "product")
    for version, text in (("v4", "假数据：按 roic 打分"), ("v5", "假数据：按 earnings_yield 打分")):
        cols = "model_version, qc_model, schema_version, universe, description" + (", product" if has_product else "")
        conn.execute(f"insert into grades_models ({cols}) values (%s, %s, 2, %s, %s{', %s' if has_product else ''})",
                     (version, version, UNIVERSE, text, *(("grades",) if has_product else ())))
    for role, version in (("primary", "v4"), ("shadow", "v5")):
        conn.execute("insert into grades_role_assignments (role, model_version, effective_from, set_by, note) "
                     "values (%s, %s, %s, 'fixture', '假数据')", (role, version, grid[0]))
    runs = 0
    for d in grid:
        for version, role, factor in (("v4", "primary", "roic"), ("v5", "shadow", "earnings_yield")):
            body = fake_payload(store, d, version, role=role, factor=factor)
            run_id = _insert_run(conn, "grades", d, version, role, store.version)
            conn.execute(
                "update job_runs set status = 'succeeded', finished_at = started_at + interval '40 seconds', "
                "payload = %s::json, payload_hash = %s, schema_version = 2, universe_name = %s, universe_size = %s, "
                "counts = %s::jsonb, data_through = %s, published_seq = nextval('job_runs_published_seq'), "
                "published_at = started_at + interval '40 seconds' where run_id = %s",
                (to_text(body), payload_hash(body), UNIVERSE, body["universe"]["size"], json.dumps(body["counts"]),
                 body["data_through"], run_id))
            with conn.cursor() as cur:
                cur.executemany(
                    "insert into grades_rows (as_of, model_version, ticker, rank, percentile, grade, reason) "
                    "values (%s, %s, %s, %s, %s, %s, %s)",
                    [(d, version, r["ticker"], r["rank"], r["percentile"], r["grade"], r.get("reason"))
                     for r in body["grades"]])
            runs += 1
    for d, kind, message in ((grid[-min(3, len(grid))], "data_not_ready", "假数据：FMP 还没有当天的收盘数据"),
                             (grid[-min(8, len(grid))], "internal", "假数据：RuntimeError('模拟的一次失败')")):
        run_id = _insert_run(conn, "data", d, "-", "primary", None)
        conn.execute("update job_runs set status = 'failed', error_kind = %s, error = %s, "
                     "finished_at = started_at + interval '5 seconds' where run_id = %s", (kind, message, run_id))
        runs += 1
    if conn.execute("select to_regclass('experiments') as t").fetchone()["t"]:
        for run_id in make_runs(store):
            run = json.loads((store.root / "runs" / run_id / "run.json").read_text())
            ev = store.root / "runs" / run_id / "evaluation.json"
            summary = json.loads(ev.read_text())["summary"] if ev.exists() else None
            conn.execute(
                "insert into experiments (run_id, kind, name, params, code_version, data_version, place, status, "
                "summary, error, started_at, finished_at) values (%s, %s, %s, %s::jsonb, %s, %s, %s, %s, %s::jsonb, %s, %s, %s)",
                (run_id, run["kind"], run["name"], json.dumps(run["params"]), run["code_version"], run["data_version"],
                 run["where"], run["status"], json.dumps(summary) if summary else None, run["error"],
                 run["started_at"], run["finished_at"]))
    return {"days": grid, "runs": runs}


def _insert_run(conn, product, as_of, model_version, role, data_version):
    import uuid
    run_id = uuid.uuid4()
    attempt = conn.execute("select count(*) + 1 as n from job_runs where product = %s and as_of = %s and model_version = %s",
                           (product, as_of, model_version)).fetchone()["n"]
    conn.execute("insert into job_runs (run_id, product, as_of, model_version, role, status, attempt, code_version, "
                 "data_version, started_at) values (%s, %s, %s, %s, %s, 'running', %s, 'fixture', %s, %s)",
                 (run_id, product, as_of, model_version, role, attempt, data_version,
                  datetime.combine(as_of - timedelta(days=1), time(23, 40))))
    return run_id


def _has_column(conn, table, column) -> bool:
    return conn.execute("select 1 from information_schema.columns where table_name = %s and column_name = %s",
                        (table, column)).fetchone() is not None
