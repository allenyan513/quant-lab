# region imports
from AlgorithmImports import *
from book import Put, MidFillModel, mid
# endregion

# 2. 信号（Alpha）：两条线，各一个 AlphaModel，main.py 都 add_alpha。
#
# DipAlpha —— 股票：上升趋势里回调了就加一笔。
#   依据：你买入那天，股票的 20 日涨幅在它自己过去一年里排第 22 百分位（45% 的买入在最低 30% 里），
#   股价在 50 日线下、200 日线上，12-1 动量排第 66 百分位。你 70% 的成交在美东 9–11 点。
#   规则（每天 decision_time，默认 10:00，用到昨天收盘为止的复权日线）：
#     回调 = 20 日涨幅在自己过去 lookback（252）天里的分位 <= dip_pct（0.30），且昨收 > 200 日均线
#     → 发 UP Insight，weight = 一笔的大小（lot，默认净值 1%），tag = "dip"。加到多少由仓位那边定。
#     已经不在股票池里的持股 → 发 FLAT（你的卖出没有固定规则，这是唯一写死的卖出；止损在 risk.py，默认关）
#
# ShortPutAlpha —— 期权：回调的股票上卖看跌期权，赚到大半就买回。
#   依据：2026 年起你卖的看跌期权（GEV、MSFT、NVDA、ORCL、TSLA、RKLB、GOOG、PEP、AVGO……）：
#   到期 40–70 天，行权价在现价下 0–10%，权利金约为股价的 2–5%，收回 75–98% 时买回（多在标的涨 5–20% 之后）。
#   规则：
#     10:00  已卖出的：权利金只剩 <= (1 − take_profit) → FLAT（profit）；离到期 <= close_dte 天且在价内 → FLAT（expiry）
#            已经过期、没有持仓的：记成作废（expired，权利金全收）
#     10:05  对今天回调的股票（跌得越多越先），同一只股票同时只卖一张、总数不超过 max_puts：
#            到期在 [min_dte, max_dte] 里选离中点最近的，行权价选离 现价 × (1 − otm) 最近、且在 [现价 × (1 − max_otm), 现价] 里的
#            → 订阅合约（下一分钟才有报价）
#     10:20  中间价 >= min_premium × 现价 才发 DOWN Insight（tag = "put"），否则跳过、退订


class DipAlpha(AlphaModel):
    def __init__(self, book, decision_time=(10, 0), lookback=252, dip_pct=0.30, trend_days=200, lot=0.01):
        self.book = book
        self.decision_time = decision_time
        self.lookback = lookback
        self.dip_pct = dip_pct
        self.trend_days = trend_days
        self.lot = lot
        self.last_day = None

    def update(self, algorithm, data) -> List[Insight]:
        if (algorithm.time.hour, algorithm.time.minute) != self.decision_time or algorithm.time.date() == self.last_day:
            return []
        self.last_day = algorithm.time.date()
        insights = []

        # 不在股票池里的持股卖掉（现金 ETF、期权、基准不算）
        for holding in algorithm.portfolio.values():
            s = holding.symbol
            if (holding.invested and s.security_type == SecurityType.EQUITY
                    and s.value != self.book.cash_etf and s not in self.book.members):
                insights.append(Insight.price(s, timedelta(minutes=1), InsightDirection.FLAT, None, None, None, None, "exit"))
                self.book.count("股票: 出池卖出")

        self.book.dips = self._dips(algorithm)
        for s in sorted(self.book.dips, key=self.book.dips.get):
            insights.append(Insight.price(s, timedelta(days=1), InsightDirection.UP, None, None, None, self.lot, "dip"))
        return insights

    def _dips(self, algorithm) -> dict:
        members = [s for s in self.book.members if algorithm.securities.contains_key(s)]
        if not members:
            return {}
        # 期权要求股票用原始价（RAW），信号要复权价，所以单独要一份复权日线；只到昨天收盘
        hist = algorithm.history(members, self.lookback + self.trend_days, Resolution.DAILY,
                                 data_normalization_mode=DataNormalizationMode.ADJUSTED)
        if hist.empty:
            return {}
        dips = {}
        for s in members:
            try:
                close = hist.loc[s]["close"]
            except KeyError:
                continue
            r20 = close.pct_change(20).dropna().iloc[-self.lookback:]
            if len(r20) < 120 or len(close) < self.trend_days:
                continue
            pct = float((r20 <= r20.iloc[-1]).mean())
            if pct <= self.dip_pct and close.iloc[-1] > close.iloc[-self.trend_days:].mean():
                dips[s] = pct
        return dips


class ShortPutAlpha(AlphaModel):
    def __init__(self, book, check_time=(10, 0), prepare_time=(10, 5), signal_time=(10, 20), max_puts=5,
                 min_dte=40, max_dte=70, otm=0.05, max_otm=0.10, min_premium=0.015, take_profit=0.75, close_dte=2):
        self.book = book
        self.check_time = check_time
        self.prepare_time = prepare_time
        self.signal_time = signal_time
        self.max_puts = max_puts
        self.min_dte, self.max_dte = min_dte, max_dte
        self.otm, self.max_otm = otm, max_otm
        self.min_premium = min_premium
        self.take_profit = take_profit
        self.close_dte = close_dte

    def update(self, algorithm, data) -> List[Insight]:
        now = (algorithm.time.hour, algorithm.time.minute)
        if now == self.check_time:
            return self._exits(algorithm)
        if now == self.prepare_time:
            self._prepare(algorithm)
        if now == self.signal_time:
            return self._signals(algorithm)
        return []

    # --- 10:00 平仓：赚够了、快到期还在价内；顺手清理过期的和用不上的合约

    def _exits(self, algorithm) -> list:
        today = algorithm.time.date()
        insights = []
        for p in self.book.with_status("open"):
            if not algorithm.portfolio[p.contract].invested:
                if p.expiry.date() < today:
                    self.book.record_close(algorithm, p, 0.0, "expired")  # 价外到期，权利金全收
                continue
            m = mid(algorithm.securities[p.contract])
            spot = algorithm.securities[p.underlying].price
            reason = None
            if 0 < m <= (1 - self.take_profit) * p.premium:
                reason = "profit"
            elif (p.expiry.date() - today).days <= self.close_dte and spot < p.strike:
                reason = "expiry"   # 你的成交里没有被指派过：快到期还在价内就买回
            if reason:
                p.status, p.reason = "closing", reason
                insights.append(Insight.price(p.contract, timedelta(minutes=1), InsightDirection.FLAT,
                                              None, None, None, None, "put"))
        for p in self.book.with_status("skipped", "rejected", "closed"):
            if not algorithm.portfolio[p.contract].invested and algorithm.securities.contains_key(p.contract):
                algorithm.remove_option_contract(p.contract)
            del self.book.puts[p.contract]
        return insights

    # --- 10:05 选合约、订阅

    def _prepare(self, algorithm) -> None:
        today = algorithm.time.date()
        live = len(self.book.with_status("prepared", "signaled", "sized", "open", "closing"))
        for s in sorted(self.book.dips, key=self.book.dips.get):
            if live >= self.max_puts:
                break
            if self.book.put_on(s):
                continue
            spot = algorithm.securities[s].price
            if spot <= 0:
                continue
            try:
                chain = list(algorithm.option_chain(s))
            except Exception:
                self.book.skip(None, "拿不到期权链")
                continue
            puts = [c for c in chain if c.right == OptionRight.PUT
                    and self.min_dte <= (c.expiry.date() - today).days <= self.max_dte
                    and spot * (1 - self.max_otm) <= c.strike <= spot]
            if not puts:
                self.book.skip(None, "没有到期和行权价合适的看跌期权")
                continue
            mid_dte = (self.min_dte + self.max_dte) / 2
            expiry = min({c.expiry for c in puts}, key=lambda e: abs((e.date() - today).days - mid_dte))
            c = min((c for c in puts if c.expiry == expiry), key=lambda c: abs(c.strike - spot * (1 - self.otm)))
            option = algorithm.add_option_contract(c.symbol, Resolution.MINUTE)
            option.set_fill_model(MidFillModel())
            self.book.puts[c.symbol] = Put(contract=c.symbol, underlying=s, ticker=s.value,
                                           strike=float(c.strike), expiry=c.expiry)
            live += 1

    # --- 10:20 看报价，权利金够就发卖出信号

    def _signals(self, algorithm) -> list:
        insights = []
        for p in self.book.with_status("prepared"):
            m = mid(algorithm.securities[p.contract])
            spot = algorithm.securities[p.underlying].price
            if m <= 0 or spot <= 0:
                self.book.skip(p, "没有报价")
                continue
            if m < self.min_premium * spot:
                self.book.skip(p, "权利金太少")
                continue
            p.status = "signaled"
            period = max(p.expiry - algorithm.time, timedelta(days=1))
            insights.append(Insight.price(p.contract, period, InsightDirection.DOWN, None, None, None, None, "put"))
        return insights
