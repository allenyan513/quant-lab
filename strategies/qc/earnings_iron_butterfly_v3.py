# region imports

from AlgorithmImports import *

# endregion

# QuantConnect（LEAN）算法，不是 qf 策略：整份贴进 QC 的 main.py 跑。QC 限 32,000 字节（中文 3 字节一个），
# 注释尽量短；v1 / v2 的来龙去脉在它们自己的文件头里。
#
# v3（2026-10-28）相对 v2：不在财报后第二天早上平仓，拿到到期日（v2 的平仓价差占价差成本的 2/3）。
#     加 entry_days_before（默认 0 = 和 v2 同一天建仓）、max_expiry_days；修了 v2 的两个 bug：
#     财报改期后同一只票做两次（ORCL、MSTR），GOOG / GOOGL 做两份。
# 结果：QC 回测 "Ugly Light Brown Leopard"，80 笔，吃满价差 −49.5k、mid −16.5k（含佣金；v2 −99.6k / −26.1k）。
#     每笔平仓成本 $468 → $207，但 42% 到期穿过翅膀（v2 次日早上 25%），mid 每笔仍约 −$160。
#
# 财报前卖铁蝶，持有到财报后最近的到期日。规则（issue #61，v3 改了平仓）：
#   建仓      bmo 前一交易日 / amc 财报当天，15:30 ET；再往前挪 entry_days_before 个交易日
#   反应日    bmo 财报当天 / amc 下一交易日
#   到期日    反应日之后第一个，离反应日超过 max_expiry_days 天就不做
#   中间档    最接近股价、call put 都有的行权价 K；隐含波动 = ATM 跨式中间价 / K
#   翅膀      跨式（美元）向下取到两边都有的档位 w
#   张数      floor(max_loss_per_trade / 每张最大亏损)，每张最大亏损 = (w − bid/ask 净权利金) × 100
#   过滤      股票成交额 > min_dollar_volume；建仓价差 / 每张最大亏损 <= max_spread_pct
#   到期日    收盘前 settle_minutes 分钟，call 边（卖 K 买 K+w）和 put 边各看一次：
#               卖的明显虚值 → 不动，过期作废；买的也明显实值 → 不动，行权和指派抵消；
#               其余 → 买回卖的，翅膀离行权价不到 pin_pct 也卖掉（"明显" = 超过 pin_pct 股价）
#             第二天还剩股票（指派对不上）就开盘后 15 分钟平掉，算进这一笔
#
# 成交按 bid / ask（市价单，偏保守）；另算一份 mid 盈亏（买回的腿按中间价，放着的按内在价值）。
# pnl_fill 取 LEAN 账上几条腿和股票的已实现盈亏（含佣金、行权）。
# 本金 25 万只为过 LEAN 的保证金（它按 宽度 × 张数 收），张数只看 max_loss_per_trade。
# QC 不给最近 90 天的数据，所以回测到 2026-07-30 为止。参数都能在 Parameters 面板改。


# earnings_source = "manual" 时用：ticker, 财报日, bmo/amc（Google Sheet 核对过的三笔）
MANUAL_EVENTS = """
TSLA,2026-10-21,amc
KO,2026-10-27,bmo
ASML,2026-10-14,bmo
"""

# 同一只票两次建仓至少隔几天：财报日改期会被当成新事件（v2 的 ORCL、MSTR）
MIN_DAYS_BETWEEN_TRADES = 20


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
        self._min_dollar_volume = float(self.get_parameter("min_dollar_volume", "1e9"))
        self._max_spread_pct = float(
            self.get_parameter("max_spread_pct", "15")
        )  # 100 = 不按价差过滤
        self._source = self.get_parameter(
            "earnings_source", "eodhd"
        ).lower()  # eodhd / manual
        self._entry_days_before = int(self.get_parameter("entry_days_before", "0"))
        self._max_expiry_days = int(self.get_parameter("max_expiry_days", "7"))
        self._pin_pct = float(self.get_parameter("pin_pct", "0.5"))
        settle_minutes = int(self.get_parameter("settle_minutes", "15"))
        prepare_h, prepare_m = self._time_param("prepare_time", "15:15")
        entry_h, entry_m = self._time_param("entry_time", "15:30")

        self.set_brokerage_model(
            BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN
        )
        # 新订阅的先用最近一笔价格做种子
        self.set_security_initializer(
            BrokerageModelSecurityInitializer(
                self.brokerage_model, FuncSecuritySeeder(self.get_last_known_prices)
            )
        )

        self._spy = self.add_equity("SPY", Resolution.MINUTE).symbol
        self.set_benchmark(self._spy)
        self._hours = self.securities[self._spy].exchange.hours

        # ticker -> (财报日, bmo/amc)，只留最新一条
        self._events = {}
        self._done = set()  # 已处理过的 (ticker, 财报日)
        self._last_open = {}  # ticker -> 最近一次建仓日
        self._moved = set()  # 已记过日志的改期 (ticker, 新日期)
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

        # 建仓前一刻才订阅合约，省一整天的分钟数据
        self.schedule.on(
            self.date_rules.every_day(self._spy),
            self.time_rules.at(prepare_h, prepare_m),
            self._prepare,
        )
        self.schedule.on(
            self.date_rules.every_day(self._spy),
            self.time_rules.at(entry_h, entry_m),
            self._enter,
        )
        # 按收盘时间倒推，提前收市的日子也在收盘前处理
        self.schedule.on(
            self.date_rules.every_day(self._spy),
            self.time_rules.before_market_close(self._spy, settle_minutes),
            self._settle,
        )
        self.schedule.on(
            self.date_rules.every_day(self._spy),
            self.time_rules.after_market_open(self._spy, 15),
            self._finalize,
        )
        self.schedule.on(
            self.date_rules.every_day(self._spy),
            self.time_rules.at(16, 5),
            self._cleanup,
        )

    # --- 财报日历

    def _select_large_caps(self, fundamental: List[Fundamental]) -> List[Symbol]:
        # 同一家公司（GOOG / GOOGL）只留成交额最大的一个
        best = {}
        for f in fundamental:
            if not (
                f.has_fundamental_data
                and f.market_cap > self._min_market_cap
                and f.dollar_volume > self._min_dollar_volume
            ):
                continue
            company = (
                getattr(getattr(f, "company_reference", None), "company_id", None)
                or f.symbol.value
            )
            if company not in best or f.dollar_volume > best[company].dollar_volume:
                best[company] = f
        self._large_caps = {f.symbol.value for f in best.values()}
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
            event = (e.report_date.date(), when)
            held = self._positions.get(ticker)
            if held and event != (held["report_date"], held["when"]):
                if (ticker, event[0]) not in self._moved:
                    self._moved.add((ticker, event[0]))
                    self.log(
                        f"{self.time.date()} {ticker} 持仓期间财报改期：{held['report_date']} {held['when']} → "
                        f"{event[0]} {when}（到期日 {held['expiry'].date()}）"
                    )
            self._events[ticker] = event
        return []

    def _schedule_for(self, report_date, when):
        """返回 (建仓日, 反应日)"""
        if when == "bmo":
            entry = self._hours.get_previous_trading_day(report_date)
            react = report_date
        else:
            entry = report_date
            react = self._hours.get_next_trading_day(report_date).date()
        for _ in range(self._entry_days_before):
            entry = self._hours.get_previous_trading_day(entry)
        return (entry.date() if hasattr(entry, "date") else entry), react

    # --- 15:15 订阅当天要建仓的合约

    def _prepare(self) -> None:
        today = self.time.date()
        if not self._hours.is_open(self.time, False):
            return  # 提前收市日，_enter 也不会建仓
        for ticker, (report_date, when) in list(self._events.items()):
            if (ticker, report_date) in self._done or ticker in self._positions:
                continue
            entry_date, react_date = self._schedule_for(report_date, when)
            if entry_date != today:
                continue
            self._done.add((ticker, report_date))
            last = self._last_open.get(ticker)
            if last and (today - last).days < MIN_DAYS_BETWEEN_TRADES:
                self.log(
                    f"{today} {ticker} {last} 刚做过（财报日 {report_date} 多半是改期），跳过"
                )
                continue
            try:
                plan = self._subscribe(ticker, react_date)
            except Exception as err:
                self.log(f"{today} {ticker} 订阅失败: {err}")
                continue
            if plan:
                plan.update(
                    ticker=ticker,
                    report_date=report_date,
                    when=when,
                    entry_date=entry_date,
                    react_date=react_date,
                )
                self._prepared[ticker] = plan

    def _subscribe(self, ticker, react_date):
        equity = self.add_equity(
            ticker, Resolution.MINUTE, data_normalization_mode=DataNormalizationMode.RAW
        )
        price = equity.price
        if price <= 0:
            return None
        chain = [
            c for c in self.option_chain(equity.symbol) if c.expiry.date() > react_date
        ]
        if not chain:
            self.log(f"{self.time.date()} {ticker} 没有反应日之后到期的期权")
            return None
        expiry = min(c.expiry for c in chain)
        if (expiry.date() - react_date).days > self._max_expiry_days:
            self.log(
                f"{self.time.date()} {ticker} 最近的到期日 {expiry.date()} 离反应日 {react_date} 超过 "
                f"{self._max_expiry_days} 天，跳过"
            )
            return None
        chain = [c for c in chain if c.expiry == expiry]

        # 翅膀不超过跨式，只订阅股价 ± 跨式（昨收估，多留 20% + 2% 股价）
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

    # --- 建仓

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

        # 挤不下时先做隐含波动大的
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
        # 盈亏 = 腿和股票在 LEAN 账上已实现盈亏从现在起的变化
        t["base_profit"] = {
            s: self.portfolio[s].net_profit
            for s in list(t["legs"].values()) + [t["equity"]]
        }
        # 要拿一周，没用上的合约现在退订，省分钟数据
        legs = set(t["legs"].values())
        for s in t["contracts"]:
            if s not in legs:
                self.remove_option_contract(s)
        t["contracts"] = list(legs)
        self._positions[t["ticker"]] = t
        self._last_open[t["ticker"]] = self.time.date()
        self.log(
            f"OPEN {t['ticker']} {t['when']} S={t['price']:.2f} K={t['strike']} w={t['width']} "
            f"exp={t['expiry'].date()} IV={t['iv_pct']:.2%} n={t['qty']} "
            f"credit mid={t['credit_mid']:.2f} bid-ask={t['credit_bidask']:.2f} "
            f"fill={t['credit_fill']:.2f}"
        )
        return True

    # --- 平仓

    def _settle(self) -> None:
        """到期日收盘前：只处理会被行权、又没有翅膀对冲的腿，其余放着过期。"""
        today = self.time.date()
        for ticker, t in self._positions.items():
            if t["expiry"].date() != today or "settle" in t:
                continue
            s = self.securities[t["equity"]].price
            k, w, buf = t["strike"], t["width"], s * self._pin_pct / 100
            to_close = []
            # sign: +1 call 边，-1 put 边
            for side, sign in (("call", 1), ("put", -1)):
                short_in = sign * (s - k)  # > 0 = 卖的那条实值（美元）
                long_in = sign * (s - (k + sign * w))
                if short_in < -buf:
                    continue  # 卖的明显虚值，翅膀更虚，一起过期
                if long_in > buf:
                    continue  # 两条都明显实值，行权和指派抵消
                to_close.append(f"short_{side}")
                if long_in >= -buf:
                    to_close.append(f"long_{side}")  # 翅膀贴着行权价，收盘后可能变实值

            debit_mid, cost_close, order_ids = 0.0, 0.0, []
            for name, sym in t["legs"].items():
                sign_leg = -1 if name.startswith("short") else 1  # 持仓方向
                sec = self.securities[sym]
                if name in to_close:
                    mid = self._mid(sec)
                    ticket = self.market_order(
                        sym, -sign_leg * t["qty"], tag=f"settle {ticker} {name}"
                    )
                    order_ids.append(ticket.order_id)
                    if ticket.status != OrderStatus.FILLED:
                        self.log(
                            f"{today} {ticker} {name} 到期日平仓没成交：{ticket.status}"
                        )
                    else:
                        cost_close += (
                            (ticket.average_fill_price - mid)
                            * ticket.quantity_filled
                            * 100
                        )
                    value = mid
                else:
                    strike = sym.id.strike_price
                    call = sym.id.option_right == OptionRight.CALL
                    value = max(s - strike, 0) if call else max(strike - s, 0)
                debit_mid += -sign_leg * value  # 卖的腿买回要花钱
            t["settle"] = dict(
                time=self.time,
                price=s,
                closed=to_close,
                debit_mid=debit_mid,
                cost_close=cost_close,
                order_ids=order_ids,
            )
            self.log(
                f"SETTLE {ticker} S={s:.2f} K={k} w={w} 平掉 {to_close or '无'}，其余放着过期"
            )

    def _finalize(self) -> None:
        """到期后第一个交易日开盘后：行权都处理完了，清掉剩下的股票，记账。"""
        today = self.time.date()
        for ticker, t in list(self._positions.items()):
            if t["expiry"].date() >= today:
                continue
            st = t.get("settle")
            if st is None:
                # _settle 没跑到（不该发生）：mid 按现价内在价值记
                self.log(f"{today} {ticker} 到期日没做处理，直接记账")
                st = dict(
                    time=self.time,
                    price=self.securities[t["equity"]].price,
                    closed=[],
                    debit_mid=0.0,
                    cost_close=0.0,
                    order_ids=[],
                )
            stock_left = self.portfolio[t["equity"]].quantity
            stock_ids = []
            if stock_left:
                # 指派和预期不一样（收盘后穿过行权价），平掉算进这一笔
                self.log(f"{today} {ticker} 到期后还剩 {stock_left:.0f} 股，平掉")
                ticket = self.market_order(
                    t["equity"], -stock_left, tag=f"stock {ticker}"
                )
                stock_ids = [ticket.order_id]
            fees = sum(
                self._fees.get(i, 0)
                for i in t["order_ids"] + st["order_ids"] + stock_ids
            )
            pnl_fill = sum(
                self.portfolio[s].net_profit - base
                for s, base in t["base_profit"].items()
            )
            n100 = t["qty"] * 100
            move = abs(st["price"] / t["price"] - 1)
            row = {
                "ticker": ticker,
                "report_date": str(t["report_date"]),
                "when": t["when"],
                "entry": str(t["entry_time"]),
                "settle": str(st["time"]),
                "expiry": str(t["expiry"].date()),
                "S_entry": round(t["price"], 2),
                "S_settle": round(st["price"], 2),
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
                "debit_mid": round(st["debit_mid"], 2),
                "closed_legs": "+".join(st["closed"]) or "none",
                "stock_left": stock_left,
                "fees": round(fees, 2),
                "pnl_fill": round(pnl_fill, 2),
                "pnl_mid": round((t["credit_mid"] - st["debit_mid"]) * n100 - fees, 2),
                "cost_open": round((t["credit_mid"] - t["credit_fill"]) * n100, 2),
                "cost_close": round(st["cost_close"], 2),
            }
            self._trades.append(row)
            del self._positions[ticker]
            self.plot("Trade PnL", "fill", row["pnl_fill"])
            self.plot("Trade PnL", "mid", row["pnl_mid"])
            self.log(
                f"CLOSE {ticker} move={row['move_pct']}% (IV {row['iv_pct']}%) n={t['qty']} "
                f"w={t['width']} credit={row['credit_fill']:.2f} 平掉 {row['closed_legs']} "
                f"pnl fill={row['pnl_fill']:.0f} mid={row['pnl_mid']:.0f} "
                f"价差 开={row['cost_open']:.0f} 平={row['cost_close']:.0f} 佣金={fees:.0f}"
            )
            self._unsubscribe(t)

    # --- 收尾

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
        if order_event.is_assignment:
            # 到期放着的实值腿被指派是正常的
            self.log(f"被指派: {order_event}")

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
        self.log(f"=== 到期时涨跌超过隐含波动的: {len(breached)} / {len(self._trades)}")
        handled = {}
        for r in self._trades:
            handled[r["closed_legs"]] = handled.get(r["closed_legs"], 0) + 1
        self.log(
            f"=== 到期日平掉的腿: {handled}  第二天还剩股票的: "
            f"{sum(1 for r in self._trades if r['stock_left'])}"
        )
        if self._positions:
            self.log(
                f"=== 回测结束时还没到期、不在上面统计里的: {sorted(self._positions)}"
            )
        for r in self._trades:
            self.log(str(r))

        self.set_runtime_statistic("Trades", str(len(self._trades)))
        self.set_runtime_statistic(
            "PnL fill", f"{sum(r['pnl_fill'] for r in self._trades):,.0f}"
        )
        self.set_runtime_statistic(
            "PnL mid", f"{sum(r['pnl_mid'] for r in self._trades):,.0f}"
        )

        # 最后才存：Object Store 没写权限会抛错，放前面会吞掉汇总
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

    # --- 工具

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
