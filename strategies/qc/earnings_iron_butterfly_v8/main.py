# region imports
from AlgorithmImports import *
from fly import FlyBook
from universe import EarningsPicksUniverse, load_picks
from alpha import ModelPickAlpha
from portfolio import MaxLossSizing
from risk import MaxOpenFlies
from execution import LegMarketExecution
# endregion

# QuantConnect（LEAN）算法，不是 qf 策略。v8 是多文件的 QC 项目，在 Square Brown Dog 里开发（和研究 notebook 同一个项目）；
# 版本存档在 strategies/qc/earnings_iron_butterfly_v8/。QC 每个文件限 32,000 字节（中文 3 字节一个）。
#
# v8（2026-10-29）在 v7 上改两件事，结构、交易规则不变：
#   1. 用 earnings_model_v2 的样本外预测（earnings_ml/oos_preds_v2.csv）：训练目标扣掉了预估价差
#      （价差模型用 v7 的 834 笔真实报价学的，FILL = 0.5 即付一半价差）+ 佣金，只用预估 ATM 报价宽度 <= 10% 的事件。
#      默认 select=pred、min_pred=0：模型预测扣成本后还赚钱的才做（不再用"当季排名"，实盘也能这么挑）。
#   2. 流动性过滤打开：max_atm_spread_pct 默认 10（v5 的门槛），建仓时 ATM 两条腿 bid/ask 宽度超过中间价 10% 的不做。
# 五个部分（详见各文件开头）：
#   1. 选股   universe.py   EarningsPicksUniverse  EODHD 财报日历 × 模型样本外预测；15:15 订阅合约
#   2. 信号   alpha.py      ModelPickAlpha         15:30 选行权价和翅膀、发建仓 Insight；平仓日 10:30 发平仓 Insight
#   3. 仓位   portfolio.py  MaxLossSizing          张数 = floor(单笔最大亏损 / 每张最大亏损)
#   4. 风控   risk.py       MaxOpenFlies           同时最多 30 只，放不下的按预测分从低到高砍
#   5. 执行   execution.py  LegMarketExecution     每条腿一张市价单，按中间价成交；四条腿要么都成交要么都不要
#   共用      fly.py        Fly / FlyBook / MidFillModel
#
# 一只铁蝶走一遍（每一步在 fly.py 的 Fly.status 上留痕）：
#   15:15  选股：今天建仓的事件，订阅股票和合约 → prepared
#   15:30  信号：选 K 和 w，发 4 条 Insight（tag = 事件 key）→ signaled；ATM 报价太宽的跳过
#          仓位：算张数 → sized；风控：持仓满了的改成 0 → rejected；执行：四条腿下单 → open（或 failed）
#   平仓日 10:30  信号：记下报价，发 4 条 FLAT Insight → closing；仓位：目标 0；执行：平掉，记一行 → closed
#   16:05  选股：退订用不上的合约
#
# 结果：没跑，研究线已停（2026-10-29）。earnings_model_v2 显示扣成本后没有一组挑法赚钱，earnings_dataset_v3 显示
#     流动性好的事件换任何结构（翅膀 1–3 倍跨式、反应日平或持有到期）按中间价也只有 −3% 到 +1%。结论见那本 notebook 开头。
#     v7 的结果见 strategies/qc/earnings_iron_butterfly_v7/main.py 开头。

PREDS_KEY = "earnings_ml/oos_preds_v2.csv"


class EarningsIronButterflyFramework(QCAlgorithm):
    def initialize(self) -> None:
        self.set_start_date(self._date_param("start", "2024-01-01"))
        self.set_end_date(self._date_param("end", "2026-07-30"))  # QC 不给最近 90 天
        self.set_cash(float(self.get_parameter("cash", "250000")))  # 只为过 LEAN 的保证金
        self._select = self.get_parameter("select", "pred")  # pred / rank / all

        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)
        # 新订阅的先用最近一笔价格做种子
        self.set_security_initializer(
            BrokerageModelSecurityInitializer(self.brokerage_model, FuncSecuritySeeder(self.get_last_known_prices))
        )
        spy = self.add_equity("SPY", Resolution.MINUTE)  # 让框架每分钟都有数据可跑，也当基准
        self.set_benchmark(spy.symbol)

        self.book = FlyBook()
        picks = load_picks(self, PREDS_KEY, self._select,
                           float(self.get_parameter("min_rank", "0.8")), float(self.get_parameter("min_pred", "0")))
        self._picks = picks

        # 1. 选股
        self.picker = EarningsPicksUniverse(self, self.book, picks, spy.exchange.hours)
        self.universe_settings.resolution = Resolution.DAILY
        self.add_universe(EODHDUpcomingEarnings, self.picker.select)
        # 2. 信号
        self.add_alpha(ModelPickAlpha(
            self.book,
            entry_time=self._time_param("entry_time", "15:30"),
            exit_time=self._time_param("exit_time", "10:30"),
            max_atm_spread_pct=float(self.get_parameter("max_atm_spread_pct", "10")),
        ))
        # 3. 仓位
        self.set_portfolio_construction(MaxLossSizing(self.book, float(self.get_parameter("max_loss_per_trade", "4000"))))
        # 4. 风控
        self.add_risk_management(MaxOpenFlies(self.book, int(self.get_parameter("max_positions", "30"))))
        # 5. 执行
        self.set_execution(LegMarketExecution(self.book))

        prepare_h, prepare_m = self._time_param("prepare_time", "15:15")
        self.schedule.on(self.date_rules.every_day(spy.symbol), self.time_rules.at(prepare_h, prepare_m), self.picker.prepare)
        self.schedule.on(self.date_rules.every_day(spy.symbol), self.time_rules.at(16, 5), self.picker.cleanup)

    def on_order_event(self, order_event: OrderEvent) -> None:
        e = order_event
        if e.status in (OrderStatus.FILLED, OrderStatus.PARTIALLY_FILLED):
            self.book.fees[e.order_id] = self.book.fees.get(e.order_id, 0) + e.order_fee.value.amount
        elif e.is_assignment:
            self.log(f"被指派: {e.symbol.value}")

    def on_end_of_algorithm(self) -> None:
        trades = self.book.trades
        self.log(f"=== select={self._select} 挑中 {len(self._picks)} 个，成交 {len(trades)} 笔")
        self.log(f"=== 跳过: {self.book.skips}")
        stuck = self.book.with_status("open", "closing")
        if stuck:
            self.log(f"=== 回测结束时还有 {len(stuck)} 只没平")
        if not trades:
            return

        def stats(rows, key):
            pnl = [r[key] for r in rows]
            risk = sum(r["max_loss"] for r in rows)
            wins = [p for p in pnl if p > 0]
            return (
                f"{len(pnl)} 笔  总 {sum(pnl):,.0f}  平均 {sum(pnl) / len(pnl):,.0f}  "
                f"盈亏 / 最大亏损 {sum(pnl) / risk:+.1%}  胜率 {len(wins) / len(pnl):.0%}  "
                f"最差 {min(pnl):,.0f}  最好 {max(pnl):,.0f}"
            )

        self.log("=== 按中间价成交（回测结果）: " + stats(trades, "pnl_fill"))
        self.log("=== 对照：按 bid / ask 成交  : " + stats(trades, "pnl_bidask"))
        self.log(f"=== 佣金 {sum(r['fees'] for r in trades):,.0f}  平均张数 {sum(r['qty'] for r in trades) / len(trades):.0f}")
        for y in sorted({r["report_date"][:4] for r in trades}):
            rows = [r for r in trades if r["report_date"][:4] == y]
            self.log(f"=== {y} 中间价: {stats(rows, 'pnl_fill')}")
            self.log(f"=== {y} bid/ask: {stats(rows, 'pnl_bidask')}")
        for lo, hi in [(0, 0.5), (0.5, 0.8), (0.8, 0.9), (0.9, 1.01)]:
            rows = [r for r in trades if lo <= r["pred_rank"] < hi]
            if rows:
                self.log(f"=== 预测排名 {lo}-{hi} 中间价: {stats(rows, 'pnl_fill')}")

        # 逐笔明细（含报价）只存 ObjectStore，在研究节点里分析（QC 条款：数据值不出云）
        cols = list(trades[0].keys())
        text = "\n".join([",".join(cols)] + [",".join(str(r[c]) for c in cols) for r in trades])
        self.object_store.save(f"earnings_ml/v8_trades_{self._select}.csv", text)

        self.set_runtime_statistic("Trades", str(len(trades)))
        for k, name in (("pnl_fill", "PnL mid fill"), ("pnl_bidask", "PnL bid/ask")):
            self.set_runtime_statistic(name, f"{sum(r[k] for r in trades):,.0f}")

    def _date_param(self, name, default):
        return datetime.strptime(self.get_parameter(name, default), "%Y-%m-%d")

    def _time_param(self, name, default):
        h, m = self.get_parameter(name, default).split(":")
        return int(h), int(m)
