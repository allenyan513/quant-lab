# region imports
from AlgorithmImports import *
from book import Book
from universe import MegaCapUniverse
from alpha import DipAlpha, ShortPutAlpha
from portfolio import LotSizing
from risk import AllenLimits
from execution import PatientLimitExecution
# endregion

# QuantConnect（LEAN）算法，不是 qf 策略。多文件 QC 项目：这个目录里的 7 个 .py 原样放进 QC 项目。
# QC 每个文件限 32,000 字节（中文 3 字节一个）。
#
# v1（2026-10-29）：从 Allen 自己的 IBKR 成交（2025-10-08 → 2026-10-27，约 600 笔）反推出的交易方式，
# 按 QC Algorithm Framework 的五个部分写：
#   1. 选股   universe.py   MegaCapUniverse        每月市值最大的 25 家
#   2. 信号   alpha.py      DipAlpha               上升趋势里回调（20 日涨幅在自己一年里最低 30%，且在 200 日线上）就加一笔
#                           ShortPutAlpha          回调的股票上卖 40–70 天、价外约 5% 的看跌期权，收回 75% 就买回
#   3. 仓位   portfolio.py  LotSizing              股票每笔 1% 往上叠到 10%；看跌期权每张名义 35% 净值；其余停在 SGOV
#   4. 风控   risk.py       AllenLimits            单只 10%、股票合计 75%、看跌期权名义合计 1.5 倍净值、权利金涨到 1.75 倍止损
#   5. 执行   execution.py  PatientLimitExecution  股票限价单当日有效、没成交第二天重挂；期权按中间价成交
#   共用      book.py       Book / Put / MidFillModel
# 没写进来的：小额题材仓（MSTR、IBIT、CLSK、SMR、RKLB……每只 <= 1%，合计亏钱）、2025 年第四季度买看涨期权（亏钱）。
#
# 研究里的提醒（qf 数据，2020 → 2026-10，市值前 25）：回调日买入后 20 天只比其他日子多赚约 0.3 个百分点；
# "只在回调时加、不主动卖"的写法年化 11.1%，同样 75% 仓位直接等权持有是 14.4%。超额主要来自"买什么"和卖看跌期权。
#
# 结果：还没跑。

START = "2021-01-01"   # SGOV 2020-05 才上市
END = "2026-07-30"     # QC 不给最近 90 天


class MyStrategy(QCAlgorithm):
    def initialize(self) -> None:
        self.set_start_date(datetime.strptime(self.get_parameter("start", START), "%Y-%m-%d"))
        self.set_end_date(datetime.strptime(self.get_parameter("end", END), "%Y-%m-%d"))
        self.set_cash(float(self.get_parameter("cash", "150000")))
        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)
        self.set_security_initializer(
            BrokerageModelSecurityInitializer(self.brokerage_model, FuncSecuritySeeder(self.get_last_known_prices))
        )
        self.default_order_properties.time_in_force = TimeInForce.DAY  # 你的限价单都是当日有效
        p = self._num
        decision = self._time_param("decision_time", "10:00")

        self.book = Book(self.get_parameter("cash_etf", "SGOV"))
        self.book.cash_symbol = self.add_equity(self.book.cash_etf, Resolution.MINUTE).symbol
        self.set_benchmark("SPY")

        # 1. 选股（期权要求标的用原始价，信号在 alpha.py 里另要复权价）
        self.universe_settings.resolution = Resolution.MINUTE
        self.universe_settings.data_normalization_mode = DataNormalizationMode.RAW
        self.set_universe_selection(MegaCapUniverse(self, self.book, top_n=int(p("top_n", 25)),
                                                    max_book_to_market=p("max_book_to_market", 0)))
        # 2. 信号
        self.add_alpha(DipAlpha(self.book, decision_time=decision, lookback=int(p("lookback", 252)),
                                dip_pct=p("dip_pct", 0.30), trend_days=int(p("trend_days", 200)), lot=p("lot", 0.01)))
        if p("puts", 1) > 0:
            self.add_alpha(ShortPutAlpha(self.book, check_time=decision, max_puts=int(p("max_puts", 5)),
                                         min_dte=int(p("min_dte", 40)), max_dte=int(p("max_dte", 70)),
                                         otm=p("otm", 0.05), max_otm=p("max_otm", 0.10),
                                         min_premium=p("min_premium", 0.015), take_profit=p("take_profit", 0.75)))
        # 3. 仓位
        self.set_portfolio_construction(LotSizing(self.book, max_name=p("max_name", 0.10),
                                                  put_notional=p("put_notional", 0.35), decision_time=decision))
        # 4. 风控
        self.add_risk_management(AllenLimits(self.book, max_name=p("max_name", 0.10), stock_share=p("stock_share", 0.75),
                                             max_put_notional=p("max_put_notional", 1.5), put_stop=p("put_stop", 1.75),
                                             stock_stop=p("stock_stop", 0)))
        # 5. 执行
        self.set_execution(PatientLimitExecution(limit_offset=p("limit_offset", 0.002)))

    def on_order_event(self, order_event: OrderEvent) -> None:
        """看跌期权的开平仓记在账本上（卖出成交 → open，买回成交 / 被指派 → closed）"""
        e = order_event
        put = self.book.puts.get(e.symbol)
        if put is None:
            return
        if e.is_assignment:
            spot = self.securities[put.underlying].price
            self.book.record_close(self, put, max(put.strike - spot, 0.0), "assigned")
            return
        if e.status != OrderStatus.FILLED:
            return
        if e.fill_quantity < 0 and put.status == "sized":
            put.status, put.premium, put.opened = "open", e.fill_price, self.time
            self.book.count("看跌期权: 卖出")
        elif e.fill_quantity > 0 and put.status == "closing":
            self.book.record_close(self, put, e.fill_price, put.reason)

    def on_end_of_algorithm(self) -> None:
        # 只打印汇总（QC 条款：数据值不出云）
        for k, v in sorted(self.book.counts.items()):
            self.log(f"=== {k}: {v}")
        rows = self.book.closed
        if not rows:
            self.log("=== 没有平掉的看跌期权")
            return
        pnl = [r["pnl"] for r in rows]
        self.log(f"=== 看跌期权 {len(rows)} 张：总盈亏 {sum(pnl):,.0f}  胜率 {sum(x > 0 for x in pnl) / len(pnl):.0%}  "
                 f"最差 {min(pnl):,.0f}  最好 {max(pnl):,.0f}  平均持有 {sum(r['days'] for r in rows) / len(rows):.0f} 天")
        for reason in ("profit", "stop", "expiry", "expired", "assigned"):
            sub = [r for r in rows if r["reason"] == reason]
            if sub:
                self.log(f"=== 平仓原因 {reason}: {len(sub)} 张，盈亏 {sum(r['pnl'] for r in sub):,.0f}")
        self.set_runtime_statistic("Put PnL", f"{sum(pnl):,.0f}")
        self.set_runtime_statistic("Puts closed", str(len(rows)))

    def _num(self, name, default) -> float:
        return float(self.get_parameter(name, str(default)))

    def _time_param(self, name, default):
        h, m = self.get_parameter(name, default).split(":")
        return int(h), int(m)
