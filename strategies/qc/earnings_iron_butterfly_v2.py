# region imports

from AlgorithmImports import *

# endregion

# QuantConnect（LEAN）算法，不是 qf 策略：整份贴进 QC 云端项目的 main.py 跑，qf 不会导入它。
#
# v2（2026-10-28）相对 v1：加流动性过滤 min_dollar_volume / max_spread_pct，回测拉到 2026-01-12 到 07-30。
# 结果：QC 回测 "Muscular Fluorescent Orange Scorpion"，2026-01-12 到 07-30，103 笔，mid −19.4k（胜率 43%），
#       吃满价差 −92.9k。过滤管住了开仓价差（中位 8%），但平仓价差是开仓的 1.9 倍；去掉不流动的票后
#       中间价也不赚了。ORCL、MSTR 各在几天内做了两次（财报日改期），GOOG / GOOGL 重复做。
#
# 财报前卖铁蝶（Short Iron Butterfly），财报后第一个上午平仓，赚 IV crush。
#
# 规则来自 quant-lab issue #61（核对过 Google Sheet 里 TSLA / KO / ASML 三笔）：
#   建仓 / 平仓   bmo：前一交易日 15:30 ET 建仓，财报当天 10:30 平仓
#                 amc：财报当天 15:30 建仓，下一交易日 10:30 平仓
#   到期日        平仓日之后的第一个到期日
#   中间行权价    最接近股价、call 和 put 都有的一档
#   隐含波动      (ATM call 中间价 + ATM put 中间价) / 中间行权价
#   翅膀宽度      隐含波动（美元）向下取到两边都有的档位
#   张数          floor(单笔最大亏损 / 每张最大亏损)，每张最大亏损 = 宽度 × 100 − 净权利金
#                 净权利金按 bid / ask 算（和成交假设一致）。按中间价算的话，权利金接近宽度时
#                 张数会偏多，吃满价差后实际最大亏损能超出上限一半以上。
#
# 没定下来的（都做成了参数）：选股是否只做 IV > 4.5%、同时最多几笔、挤不下时先做哪几只。
#
# 成交：用 combo 市价单，每条腿按 bid / ask 成交 —— 买翅膀付 ask、卖中间收 bid，等于每次都吃满价差，
# 是偏保守的估计。另外按中间价算了一份 "mid" 盈亏，两者之间大致就是真实成交的范围。
#
# 本金：LEAN 对铁蝶收的保证金是 宽度 × 100 × 张数 = 最大亏损 + 收到的权利金，翅膀取到跨式价格时
# 权利金占宽度七八成，一笔要占 1–2.5 万。IB Reg-T 下实际占用约等于最大亏损。所以回测本金默认放大到
# 25 万，只为不让 LEAN 的保证金卡住；张数只看 max_loss_per_trade，跟本金无关，每笔盈亏不受影响。
# 账户收益率请按真实账户（account 参数）自己算，结尾日志里有。
#
# 流动性（2026-10-28 那次 7 月回测后加的）：72 笔按中间价 +9.5k、胜率 60%，吃满价差却 −153k ——
# 一来一回的价差中位数占到这笔最大亏损的 77%，只有价差 < 10% 的 3 笔吃完价差还赚。所以两道过滤：
#   min_dollar_volume  股票前一天成交额下限，期权通常也跟着活跃
#   max_spread_pct     建仓时 (中间价权利金 − bid/ask 权利金) / 每张最大亏损 的上限。平仓那边的价差
#                      一般更宽（7 月是开仓的 1.3 倍），所以一来一回大约是这个数的 2.3 倍
#
# 回测区间默认 2026-01-12 到 2026-07-30，覆盖 1 月、4 月、7 月三个财报季。7-30 是 QC 这档账户能用的
# 最后一天（它扣住最近 90 天的数据），之后的日期会被截掉；到那天还没平的仓不计入每笔统计。
#
# 日志：每个建仓日在控制台（debug）只打一行汇总；每只股票为什么跳过、开平仓明细都在 Logs 页（log），
# 避免控制台限流把报错挡掉。
#
# 所有参数都能在 QC 网页右侧 Parameters 面板里改，不用改代码。


# earnings_source = "manual" 时用这张表：ticker, 财报日, bmo/amc。
# 下面三笔是 Google Sheet 里核对过的，用来对照表里的价格（回测区间要覆盖 2026-10）。
MANUAL_EVENTS = """
TSLA,2026-10-21,amc
KO,2026-10-27,bmo
ASML,2026-10-14,bmo
"""


class EarningsIronButterfly(QCAlgorithm):
    def initialize(self) -> None:
        self.set_start_date(self._date_param("start", "2026-01-12"))
        self.set_end_date(self._date_param("end", "2026-07-30"))
        self.set_cash(float(self.get_parameter("cash", "250000")))
        self._account = float(
            self.get_parameter("account", "30000")
        )  # 真实账户，只用来算收益率

        self._max_loss_per_trade = float(
            self.get_parameter("max_loss_per_trade", "3000")
        )
        self._max_positions = int(self.get_parameter("max_positions", "7"))
        self._min_iv_pct = float(
            self.get_parameter("min_iv_pct", "0")
        )  # 4.5 = 只做 IV > 4.5%
        self._min_market_cap = float(self.get_parameter("min_market_cap", "1e10"))
        self._min_dollar_volume = float(
            self.get_parameter("min_dollar_volume", "1e9")
        )
        self._max_spread_pct = float(
            self.get_parameter("max_spread_pct", "15")
        )  # 100 = 不按价差过滤
        self._source = self.get_parameter(
            "earnings_source", "eodhd"
        ).lower()  # eodhd / manual
        prepare_h, prepare_m = self._time_param("prepare_time", "15:15")
        entry_h, entry_m = self._time_param("entry_time", "15:30")
        exit_h, exit_m = self._time_param("exit_time", "10:30")

        self.set_brokerage_model(
            BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN
        )
        # 新加进来的股票 / 期权先用最近一笔价格做种子，订阅后马上就有价格
        self.set_security_initializer(
            BrokerageModelSecurityInitializer(
                self.brokerage_model, FuncSecuritySeeder(self.get_last_known_prices)
            )
        )

        self._spy = self.add_equity("SPY", Resolution.MINUTE).symbol
        self.set_benchmark(self._spy)
        self._hours = self.securities[self._spy].exchange.hours

        # 财报事件：ticker -> (财报日, "bmo"/"amc")，同一只股票只留最新的一条
        self._events = {}
        self._done = set()  # 已处理过的 (ticker, 财报日)
        self._large_caps = set()
        self._prepared = {}  # ticker -> 当天准备建仓的事件
        self._positions = {}  # ticker -> 持仓
        self._fees = {}  # order_id -> 佣金
        self._trades = []

        if self._source == "manual":
            for line in MANUAL_EVENTS.strip().splitlines():
                ticker, day, when = [x.strip() for x in line.split(",")]
                self._events[ticker.upper()] = (
                    datetime.strptime(day, "%Y-%m-%d").date(),
                    when.lower(),
                )
        else:
            self.universe_settings.resolution = Resolution.DAILY
            self.add_universe(self._select_large_caps)
            self.add_universe(EODHDUpcomingEarnings, self._select_earnings)

        # 建仓前一刻才订阅合约：早上就订的话要跑一整天上千个合约的分钟数据，回测慢很多
        self.schedule.on(
            self.date_rules.every_day(self._spy),
            self.time_rules.at(prepare_h, prepare_m),
            self._prepare,
        )
        self.schedule.on(
            self.date_rules.every_day(self._spy),
            self.time_rules.at(exit_h, exit_m),
            self._exit,
        )
        self.schedule.on(
            self.date_rules.every_day(self._spy),
            self.time_rules.at(entry_h, entry_m),
            self._enter,
        )
        self.schedule.on(
            self.date_rules.every_day(self._spy),
            self.time_rules.at(16, 5),
            self._cleanup,
        )

    # ---------------------------------------------------------------- 财报日历

    def _select_large_caps(self, fundamental: List[Fundamental]) -> List[Symbol]:
        self._large_caps = {
            f.symbol.value
            for f in fundamental
            if f.has_fundamental_data
            and f.market_cap > self._min_market_cap
            and f.dollar_volume > self._min_dollar_volume
        }
        return []

    def _select_earnings(self, earnings: List[EODHDUpcomingEarnings]) -> List[Symbol]:
        for e in earnings:
            ticker = e.symbol.value
            if ticker not in self._large_caps:
                continue
            if e.report_time == EODHD.ReportTime.BEFORE_MARKET:
                when = "bmo"
            elif e.report_time == EODHD.ReportTime.AFTER_MARKET:
                when = "amc"
            else:
                continue
            self._events[ticker] = (e.report_date.date(), when)
        return []

    def _schedule_for(self, report_date, when):
        """返回 (建仓日, 平仓日)"""
        if when == "bmo":
            return self._hours.get_previous_trading_day(report_date).date(), report_date
        return report_date, self._hours.get_next_trading_day(report_date).date()

    # ---------------------------------------------------------------- 15:15 订阅当天要建仓的合约

    def _prepare(self) -> None:
        today = self.time.date()
        if not self._hours.is_open(self.time, False):
            return  # 提前收市日，_enter 也不会建仓
        for ticker, (report_date, when) in list(self._events.items()):
            if (ticker, report_date) in self._done or ticker in self._positions:
                continue
            entry_date, exit_date = self._schedule_for(report_date, when)
            if entry_date != today:
                continue
            self._done.add((ticker, report_date))
            try:
                plan = self._subscribe(ticker, exit_date)
            except Exception as err:
                self.log(f"{today} {ticker} 订阅失败: {err}")
                continue
            if plan:
                plan.update(
                    ticker=ticker,
                    report_date=report_date,
                    when=when,
                    entry_date=entry_date,
                    exit_date=exit_date,
                )
                self._prepared[ticker] = plan

    def _subscribe(self, ticker, exit_date):
        equity = self.add_equity(
            ticker, Resolution.MINUTE, data_normalization_mode=DataNormalizationMode.RAW
        )
        price = equity.price
        if price <= 0:
            return None
        chain = [
            c for c in self.option_chain(equity.symbol) if c.expiry.date() > exit_date
        ]
        if not chain:
            self.log(f"{self.time.date()} {ticker} 没有平仓日之后到期的期权")
            return None
        expiry = min(c.expiry for c in chain)
        chain = [c for c in chain if c.expiry == expiry]

        # 翅膀不会超过跨式价格，所以只订阅股价 ± 跨式的行权价。跨式用昨天收盘估，
        # 多留 20% 和 2% 股价，盖住档位间距和当天的涨跌
        calls = {c.strike: c for c in chain if c.right == OptionRight.CALL}
        puts = {c.strike: c for c in chain if c.right == OptionRight.PUT}
        both = sorted(set(calls) & set(puts))
        if not both:
            return None
        k0 = min(both, key=lambda k: abs(k - price))
        straddle = (calls[k0].last_price or 0) + (puts[k0].last_price or 0)
        band = 1.2 * straddle + 0.02 * price

        symbols = []
        for c in chain:
            if abs(c.strike - price) <= band:
                option = self.add_option_contract(c.symbol, Resolution.MINUTE)
                option.set_option_assignment_model(NullOptionAssignmentModel())
                symbols.append(c.symbol)
        return {"equity": equity.symbol, "expiry": expiry, "contracts": symbols}

    # ---------------------------------------------------------------- 建仓

    def _enter(self) -> None:
        if not self._prepared:
            return
        today = self.time.date()
        if not self._hours.is_open(self.time, False):
            self.log(f"{today} 市场已收盘（提前收市日），今天不建仓")
            return

        candidates = []
        for ticker, plan in self._prepared.items():
            trade = self._build(plan)
            if trade:
                candidates.append(trade)

        # 挤不下时先做隐含波动大的；没开成的不占名额，接着往下做
        candidates.sort(key=lambda t: t["iv_pct"], reverse=True)
        opened, failed, full = 0, 0, 0
        for trade in candidates:
            if len(self._positions) >= self._max_positions:
                self.log(
                    f"{today} {trade['ticker']} 超过同时最多 {self._max_positions} 笔，跳过"
                )
                full += 1
            elif self._open(trade):
                opened += 1
            else:
                failed += 1
        self.debug(
            f"{today} 准备 {len(self._prepared)} 只：开 {opened}，没成交 {failed}，"
            f"超过 {self._max_positions} 笔 {full}，规则内跳过 {len(self._prepared) - len(candidates)}"
            f"（明细在 Logs）"
        )

    def _build(self, plan):
        ticker = plan["ticker"]
        price = self.securities[plan["equity"]].price
        calls, puts = {}, {}
        for s in plan["contracts"]:
            sec = self.securities[s]
            if sec.bid_price <= 0 or sec.ask_price <= 0:
                continue
            (calls if s.id.option_right == OptionRight.CALL else puts)[
                s.id.strike_price
            ] = sec
        both = sorted(set(calls) & set(puts))
        if price <= 0 or not both:
            self.log(f"{self.time.date()} {ticker} 没有报价，跳过")
            return None

        k = min(both, key=lambda x: abs(x - price))
        straddle = self._mid(calls[k]) + self._mid(puts[k])
        iv_pct = straddle / k
        if iv_pct * 100 < self._min_iv_pct:
            self.log(
                f"{self.time.date()} {ticker} IV {iv_pct:.2%} < {self._min_iv_pct}%，跳过"
            )
            return None

        widths = [
            w
            for w in set(c - k for c in calls if c > k)
            & set(k - p for p in puts if p < k)
            if w <= straddle + 1e-9
        ]
        if not widths:
            self.log(
                f"{self.time.date()} {ticker} 跨式 {straddle:.2f} 不够一档翅膀，跳过"
            )
            return None
        w = max(widths)
        legs = {
            "short_call": calls[k],
            "short_put": puts[k],
            "long_call": calls[k + w],
            "long_put": puts[k - w],
        }

        credit_mid = round(
            self._mid(legs["short_call"])
            + self._mid(legs["short_put"])
            - self._mid(legs["long_call"])
            - self._mid(legs["long_put"]),
            2,
        )
        credit_bidask = round(
            legs["short_call"].bid_price
            + legs["short_put"].bid_price
            - legs["long_call"].ask_price
            - legs["long_put"].ask_price,
            2,
        )
        loss_per_contract = round(w * 100 - credit_bidask * 100, 2)
        if credit_mid <= 0 or credit_bidask <= 0 or loss_per_contract <= 0:
            self.log(
                f"{self.time.date()} {ticker} 净权利金 mid {credit_mid:.2f} / bid-ask {credit_bidask:.2f}，跳过"
            )
            return None
        spread_pct = (credit_mid - credit_bidask) * 100 / loss_per_contract
        if spread_pct * 100 > self._max_spread_pct:
            self.log(
                f"{self.time.date()} {ticker} 建仓价差占最大亏损 {spread_pct:.0%} > {self._max_spread_pct}%，跳过"
            )
            return None
        qty = int(self._max_loss_per_trade // loss_per_contract)
        if qty < 1:
            self.log(
                f"{self.time.date()} {ticker} 每张最大亏损 {loss_per_contract:.0f} 超过上限，跳过"
            )
            return None

        return dict(
            plan,
            price=price,
            strike=k,
            width=w,
            straddle=straddle,
            iv_pct=iv_pct,
            legs={name: sec.symbol for name, sec in legs.items()},
            credit_mid=credit_mid,
            credit_bidask=credit_bidask,
            qty=qty,
            loss_per_contract=loss_per_contract,
            spread_pct=spread_pct,
        )

    def _open(self, t) -> bool:
        legs = [
            Leg.create(t["legs"]["short_call"], -1),
            Leg.create(t["legs"]["short_put"], -1),
            Leg.create(t["legs"]["long_call"], 1),
            Leg.create(t["legs"]["long_put"], 1),
        ]
        tickets = self.combo_market_order(legs, t["qty"], tag=f"open {t['ticker']}")
        if not all(x.status == OrderStatus.FILLED for x in tickets):
            self.log(
                f"{self.time.date()} {t['ticker']} 建仓没有全部成交（{[str(x.status) for x in tickets]}），"
                f"平掉已成交的腿"
            )
            for x in tickets:
                if self.portfolio[x.symbol].invested:
                    self.liquidate(x.symbol)
            return False
        t["entry_time"] = self.time
        t["credit_fill"] = (
            -sum(x.quantity_filled * x.average_fill_price for x in tickets) / t["qty"]
        )
        t["order_ids"] = [x.order_id for x in tickets]
        self._positions[t["ticker"]] = t
        self.log(
            f"OPEN {t['ticker']} {t['when']} S={t['price']:.2f} K={t['strike']} w={t['width']} "
            f"exp={t['expiry'].date()} IV={t['iv_pct']:.2%} n={t['qty']} "
            f"credit mid={t['credit_mid']:.2f} bid-ask={t['credit_bidask']:.2f} "
            f"fill={t['credit_fill']:.2f}"
        )
        return True

    # ---------------------------------------------------------------- 平仓

    def _exit(self) -> None:
        today = self.time.date()
        for ticker, t in list(self._positions.items()):
            if t["exit_date"] > today:
                continue
            secs = {name: self.securities[s] for name, s in t["legs"].items()}
            debit_mid = (
                self._mid(secs["short_call"])
                + self._mid(secs["short_put"])
                - self._mid(secs["long_call"])
                - self._mid(secs["long_put"])
            )
            legs = [
                Leg.create(t["legs"]["short_call"], -1),
                Leg.create(t["legs"]["short_put"], -1),
                Leg.create(t["legs"]["long_call"], 1),
                Leg.create(t["legs"]["long_put"], 1),
            ]
            tickets = self.combo_market_order(legs, -t["qty"], tag=f"close {ticker}")
            for x in tickets:  # 万一没成交，逐腿兜底平掉
                if self.portfolio[x.symbol].invested:
                    self.liquidate(x.symbol, tag=f"close {ticker} fallback")
            debit_fill = (
                sum(x.quantity_filled * x.average_fill_price for x in tickets)
                / t["qty"]
            )
            fees = sum(
                self._fees.get(i, 0)
                for i in t["order_ids"] + [x.order_id for x in tickets]
            )

            exit_price = self.securities[t["equity"]].price
            move = abs(exit_price / t["price"] - 1)
            n100 = t["qty"] * 100
            row = {
                "ticker": ticker,
                "report_date": str(t["report_date"]),
                "when": t["when"],
                "entry": str(t["entry_time"]),
                "exit": str(self.time),
                "expiry": str(t["expiry"].date()),
                "S_entry": round(t["price"], 2),
                "S_exit": round(exit_price, 2),
                "K": t["strike"],
                "width": t["width"],
                "iv_pct": round(t["iv_pct"] * 100, 2),
                "move_pct": round(move * 100, 2),
                "move_over_iv": round(move / t["iv_pct"], 2),
                "spread_pct": round(t["spread_pct"] * 100, 1),
                "qty": t["qty"],
                "max_loss": round(t["loss_per_contract"] * t["qty"], 2),
                "credit_mid": round(t["credit_mid"], 2),
                "credit_bidask": round(t["credit_bidask"], 2),
                "credit_fill": round(t["credit_fill"], 2),
                "debit_mid": round(debit_mid, 2),
                "debit_fill": round(debit_fill, 2),
                "fees": round(fees, 2),
                "pnl_fill": round((t["credit_fill"] - debit_fill) * n100 - fees, 2),
                "pnl_mid": round((t["credit_mid"] - debit_mid) * n100 - fees, 2),
                # 吃价差的代价，开 / 平各一份：qty 按 (宽度 − 权利金) 定，权利金接近宽度时张数很大，
                # 每张的价差不变，这两项会盖过 max_loss
                "cost_open": round((t["credit_mid"] - t["credit_fill"]) * n100, 2),
                "cost_close": round((debit_fill - debit_mid) * n100, 2),
            }
            self._trades.append(row)
            del self._positions[ticker]
            self.plot("Trade PnL", "fill", row["pnl_fill"])
            self.plot("Trade PnL", "mid", row["pnl_mid"])
            self.log(
                f"CLOSE {ticker} move={row['move_pct']}% (IV {row['iv_pct']}%) n={t['qty']} "
                f"w={t['width']} credit={row['credit_fill']:.2f} "
                f"pnl fill={row['pnl_fill']:.0f} mid={row['pnl_mid']:.0f} "
                f"价差 开={row['cost_open']:.0f} 平={row['cost_close']:.0f} 佣金={fees:.0f}"
            )
            self._unsubscribe(t)

    # ---------------------------------------------------------------- 收尾

    def _cleanup(self) -> None:
        # 当天准备了但没建仓的，退订
        for ticker, plan in list(self._prepared.items()):
            if ticker not in self._positions:
                self._unsubscribe(plan)
        self._prepared = {}
        # 已经过去的事件不再留着
        today = self.time.date()
        for ticker, (report_date, _) in list(self._events.items()):
            if report_date < today - timedelta(days=5):
                del self._events[ticker]

    def _unsubscribe(self, plan) -> None:
        for s in plan["contracts"]:
            if not self.portfolio[s].invested:
                self.remove_option_contract(s)
        if not self.portfolio[plan["equity"]].invested and plan["equity"] != self._spy:
            self.remove_security(plan["equity"])

    def on_order_event(self, order_event: OrderEvent) -> None:
        if (
            order_event.status == OrderStatus.FILLED
            or order_event.status == OrderStatus.PARTIALLY_FILLED
        ):
            fee = order_event.order_fee.value.amount
            self._fees[order_event.order_id] = (
                self._fees.get(order_event.order_id, 0) + fee
            )
        elif order_event.is_assignment:
            self.debug(f"被指派: {order_event}")

    def on_end_of_algorithm(self) -> None:
        if not self._trades:
            self.log("没有成交任何一笔")
            return

        def stats(rows, key):
            pnl = [r[key] for r in rows]
            wins = [p for p in pnl if p > 0]
            return (
                f"{len(pnl)} 笔  总 {sum(pnl):,.0f}（账户 {sum(pnl) / self._account:+.1%}）  "
                f"平均 {sum(pnl) / len(pnl):,.0f}  "
                f"胜率 {len(wins) / len(pnl):.0%}  最差 {min(pnl):,.0f}  最好 {max(pnl):,.0f}  "
                f"去掉最好一笔 {sum(pnl) - max(pnl):,.0f}"
            )

        self.log(
            f"=== 账户按 {self._account:,.0f} 算（回测本金放大只为过 LEAN 的保证金）"
        )
        self.log("=== 全部（吃满价差）: " + stats(self._trades, "pnl_fill"))
        self.log("=== 全部（中间价）  : " + stats(self._trades, "pnl_mid"))
        self.log(
            f"=== 价差成本 开 {sum(r['cost_open'] for r in self._trades):,.0f}  "
            f"平 {sum(r['cost_close'] for r in self._trades):,.0f}  "
            f"佣金 {sum(r['fees'] for r in self._trades):,.0f}  "
            f"平均张数 {sum(r['qty'] for r in self._trades) / len(self._trades):.0f}"
        )
        for lo, hi in [(0, 3), (3, 4.5), (4.5, 6), (6, 100)]:
            rows = [r for r in self._trades if lo <= r["iv_pct"] < hi]
            if rows:
                self.log(f"=== IV {lo}-{hi}%  fill: {stats(rows, 'pnl_fill')}")
        for lo, hi in [(0, 5), (5, 10), (10, 15), (15, 100)]:
            rows = [r for r in self._trades if lo <= r["spread_pct"] < hi]
            if rows:
                self.log(f"=== 建仓价差 {lo}-{hi}%  fill: {stats(rows, 'pnl_fill')}")
        breached = [r for r in self._trades if r["move_over_iv"] > 1]
        self.log(f"=== 实际涨跌超过隐含波动的: {len(breached)} / {len(self._trades)}")
        for r in self._trades:
            self.log(str(r))

        self.set_runtime_statistic("Trades", str(len(self._trades)))
        self.set_runtime_statistic(
            "PnL fill", f"{sum(r['pnl_fill'] for r in self._trades):,.0f}"
        )
        self.set_runtime_statistic(
            "PnL mid", f"{sum(r['pnl_mid'] for r in self._trades):,.0f}"
        )

        # 最后才存：组织的 Object Store 没给写权限时会抛错（2026-07 那次回测就是这样），
        # 放在前面会把上面的汇总一起吞掉。存不了也没关系，每笔明细已经在 Logs 里。
        cols = list(self._trades[0].keys())
        csv = (
            ",".join(cols)
            + "\n"
            + "\n".join(",".join(str(r[c]) for c in cols) for r in self._trades)
        )
        try:
            self.object_store.save("earnings_ifly_trades.csv", csv)
        except Exception as err:
            self.log(
                f"Object Store 存不了 earnings_ifly_trades.csv（{err}），明细见上面的 Logs"
            )

    # ---------------------------------------------------------------- 工具

    @staticmethod
    def _mid(sec) -> float:
        if sec.bid_price > 0 and sec.ask_price > 0:
            return (sec.bid_price + sec.ask_price) / 2
        return sec.price

    def _date_param(self, name, default):
        return datetime.strptime(self.get_parameter(name, default), "%Y-%m-%d")

    def _time_param(self, name, default):
        h, m = self.get_parameter(name, default).split(":")
        return int(h), int(m)
