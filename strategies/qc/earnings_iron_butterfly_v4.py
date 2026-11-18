# region imports

from AlgorithmImports import *

# endregion

# QuantConnect（LEAN）算法，不是 qf 策略：整份贴进 QC 的 main.py 跑。QC 限 32,000 字节（中文 3 字节一个），
# 注释尽量短；v1–v3 的来龙去脉在它们自己的文件头里。
#
# v4（2026-10-28）相对 v3：按每只票的历史挑票。v3 按中间价每笔仍约 −$160：这些大票的财报波动
#     市场定价大致公平，省成本救不回来，要找"历史上经常涨跌比隐含小"的票。去掉了 manual 模式
#     （它的日期在 QC 扣住的最近 90 天里，跑不了）。
# 结果：QC 回测 "Emotional Brown Fox"，35 笔，吃满价差 −31.6k、mid −14.3k（含佣金），每笔 mid −$392（v3 −$158）。
#     过滤没有挑票能力：v3 里被留下的 31 笔 mid 每笔 −$185，被筛掉的 49 笔 −$142，穿翅膀 45% vs 41%。
#
# 财报前卖铁蝶，持有到财报后最近的到期日。规则（issue #61，v3 改了平仓，v4 加了历史）：
#   建仓      bmo 前一交易日 / amc 财报当天，15:30 ET；再往前挪 entry_days_before 个交易日
#   反应日    bmo 财报当天 / amc 下一交易日
#   到期日    反应日之后第一个，离反应日超过 max_expiry_days 天就不做
#   中间档    最接近股价、call put 都有的行权价 K；隐含波动 = ATM 跨式中间价 / K
#   翅膀      跨式（美元）向下取到两边都有的档位 w
#   张数      floor(max_loss_per_trade / 每张最大亏损)，每张最大亏损 = (w − bid/ask 净权利金) × 100
#   过滤      股票成交额 > min_dollar_volume；建仓价差 / 每张最大亏损 <= max_spread_pct
#   历史      最近 hist_events 次财报（至少 min_hist_events 次）的反应日涨跌（前一收盘 → 反应日收盘，
#             复权日线），超过这次隐含波动的占比 <= max_breach_pct 才做。财报日来自回测开始前
#             hist_days 天的 warm-up 里 EODHD 列过的日期，改期的只留最后一次
#   到期日    收盘前 settle_minutes 分钟，call / put 边各看一次：卖的明显虚值 → 不动；买的也明显实值
#             → 不动（行权抵消）；其余买回卖的，翅膀离行权价 < pin_pct 也卖掉。剩下的股票次日开盘平
#
# 成交按 bid / ask（偏保守），另算 mid 盈亏（买回的腿按中间价，放着的按内在价值）；pnl_fill 取 LEAN 账上
# 已实现盈亏（含佣金、行权）。本金 25 万只为过 LEAN 的保证金。QC 不给最近 90 天数据，回测到 07-30。


# 同一只票两次建仓至少隔几天：财报日改期会被当成新事件（v2 的 ORCL、MSTR）
MIN_DAYS_BETWEEN_TRADES = 20


class EarningsIronButterfly(QCAlgorithm):
    def initialize(self) -> None:
        self.set_start_date(self._date_param("start", "2026-01-12"))
        self.set_end_date(self._date_param("end", "2026-07-30"))
        self.set_cash(float(self.get_parameter("cash", "250000")))
        self._account = float(self.get_parameter("account", "30000"))  # 只用来算收益率

        self._max_loss_per_trade = float(self.get_parameter("max_loss_per_trade", "3000"))
        self._max_positions = int(self.get_parameter("max_positions", "7"))
        self._min_iv_pct = float(self.get_parameter("min_iv_pct", "0"))
        self._min_market_cap = float(self.get_parameter("min_market_cap", "1e10"))
        self._min_dollar_volume = float(self.get_parameter("min_dollar_volume", "1e9"))
        self._max_spread_pct = float(self.get_parameter("max_spread_pct", "15"))
        self._hist_events = int(self.get_parameter("hist_events", "8"))
        self._min_hist_events = int(self.get_parameter("min_hist_events", "6"))
        self._max_breach_pct = float(self.get_parameter("max_breach_pct", "25"))
        self.set_warm_up(timedelta(days=int(self.get_parameter("hist_days", "1100"))))
        self._entry_days_before = int(self.get_parameter("entry_days_before", "0"))
        self._max_expiry_days = int(self.get_parameter("max_expiry_days", "7"))
        self._pin_pct = float(self.get_parameter("pin_pct", "0.5"))
        settle_minutes = int(self.get_parameter("settle_minutes", "15"))
        prepare_h, prepare_m = self._time_param("prepare_time", "15:15")
        entry_h, entry_m = self._time_param("entry_time", "15:30")

        self.set_brokerage_model(BrokerageName.INTERACTIVE_BROKERS_BROKERAGE, AccountType.MARGIN)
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
        self._history = {}  # ticker -> [(财报日, bmo/amc), ...]，所有票，按时间
        self._symbols = {}  # ticker -> Symbol，取历史日线用
        self._skips = {"历史不足": 0, "历史常超隐含": 0}

        self.universe_settings.resolution = Resolution.DAILY
        self.add_universe(self._select_large_caps)
        self.add_universe(EODHDUpcomingEarnings, self._select_earnings)

        # 建仓前一刻才订阅合约（省分钟数据）；settle 按收盘倒推，提前收市也赶得上
        tr = self.time_rules
        for at, fn in [
            (tr.at(prepare_h, prepare_m), self._prepare),
            (tr.at(entry_h, entry_m), self._enter),
            (tr.before_market_close(self._spy, settle_minutes), self._settle),
            (tr.after_market_open(self._spy, 15), self._finalize),
            (tr.at(16, 5), self._cleanup),
        ]:
            self.schedule.on(self.date_rules.every_day(self._spy), at, fn)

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
            if e.report_time == EODHD.ReportTime.BEFORE_MARKET:
                when = "bmo"
            elif e.report_time == EODHD.ReportTime.AFTER_MARKET:
                when = "amc"
            else:
                continue
            event = (e.report_date.date(), when)
            # 所有票都记历史（warm-up 里也记）；20 天内又列一次 = 改期，只留最新的
            h = self._history.setdefault(ticker, [])
            if h and abs((event[0] - h[-1][0]).days) < MIN_DAYS_BETWEEN_TRADES:
                h[-1] = event
            elif not h or event[0] > h[-1][0]:
                h.append(event)
            self._symbols[ticker] = e.symbol
            if self.is_warming_up or ticker not in self._large_caps:
                continue
            held = self._positions.get(ticker)
            if held and event != (held["report_date"], held["when"]):
                if (ticker, event[0]) not in self._moved:
                    self._moved.add((ticker, event[0]))
                    self.log(f"{self.time.date()} {ticker} 持仓中改期 → {event}，到期 {held['expiry'].date()}")
            self._events[ticker] = event
        return []

    def _base_react(self, d, when):
        """(财报前最后一个收盘日, 反应日)"""
        if when == "bmo":
            return self._hours.get_previous_trading_day(d).date(), d
        return d, self._hours.get_next_trading_day(d).date()

    def _schedule_for(self, report_date, when):
        """返回 (建仓日, 反应日)；建仓日 = 财报前最后一个收盘日，再往前挪 entry_days_before 天"""
        entry, react = self._base_react(report_date, when)
        for _ in range(self._entry_days_before):
            entry = self._hours.get_previous_trading_day(entry).date()
        return entry, react

    def _past_moves(self, ticker, report_date):
        """这只票此前最近 hist_events 次财报的反应日涨跌（绝对值），取不到的跳过"""
        cutoff = report_date - timedelta(days=MIN_DAYS_BETWEEN_TRADES)
        past = [e for e in self._history.get(ticker, []) if e[0] < cutoff]
        spans = [self._base_react(d, w) for d, w in past[-self._hist_events :]]
        if len(spans) < self._min_hist_events:
            return []
        first = spans[0][0] - timedelta(days=7)
        bars = self.history[TradeBar](
            self._symbols[ticker],
            datetime(first.year, first.month, first.day),
            self.time,
            Resolution.DAILY,
        )
        close = {b.time.date(): b.close for b in bars}
        return [
            abs(close[r] / close[b] - 1)
            for b, r in spans
            if close.get(b, 0) > 0 and r in close
        ]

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
                moves = self._past_moves(ticker, report_date)
                if len(moves) < self._min_hist_events:
                    self._skips["历史不足"] += 1
                    self.log(f"{today} {ticker} 只有 {len(moves)} 次历史财报涨跌，跳过")
                    continue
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
                    moves=moves,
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
        moves = plan["moves"]
        breach = sum(m > iv_pct for m in moves) / len(moves)
        if breach * 100 > self._max_breach_pct:
            self._skips["历史常超隐含"] += 1
            self.log(f"{self.time.date()} {ticker} 过去 {len(moves)} 次有 {breach:.0%} 超过隐含 {iv_pct:.2%}，跳过")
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
            breach=breach,
            hist_ratio=sorted(moves)[len(moves) // 2] / iv_pct,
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
            st = t.get("settle") or dict(  # _settle 没跑到（不该发生）
                time=self.time, price=self.securities[t["equity"]].price,
                closed=["?"], debit_mid=0.0, cost_close=0.0, order_ids=[])
            stock_left = self.portfolio[t["equity"]].quantity
            stock_ids = []
            if stock_left:
                # 指派和预期不一样（收盘后穿过行权价），平掉算进这一笔
                self.log(f"{today} {ticker} 到期后还剩 {stock_left:.0f} 股，平掉")
                ticket = self.market_order(t["equity"], -stock_left, tag=f"stock {ticker}")
                stock_ids = [ticket.order_id]
            fees = sum(self._fees.get(i, 0) for i in t["order_ids"] + st["order_ids"] + stock_ids)
            pnl_fill = sum(self.portfolio[s].net_profit - b for s, b in t["base_profit"].items())
            n100 = t["qty"] * 100
            move = abs(st["price"] / t["price"] - 1)
            row = {
                "ticker": ticker,
                "report_date": str(t["report_date"]),
                "when": t["when"],
                "expiry": str(t["expiry"].date()),
                "S_entry": round(t["price"], 2),
                "S_settle": round(st["price"], 2),
                "K": t["strike"],
                "width": t["width"],
                "iv_pct": round(t["iv_pct"] * 100, 2),
                "move_pct": round(move * 100, 2),
                "move_over_iv": round(move / t["iv_pct"], 2),
                "spread_pct": round(t["spread_pct"] * 100, 1),
                "hist_breach": round(t["breach"] * 100),
                "hist_ratio": round(t["hist_ratio"], 2),
                "qty": t["qty"],
                "max_loss": round(t["loss_per_contract"] * t["qty"], 2),
                "credit_mid": round(t["credit_mid"], 2),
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
        e = order_event
        if e.status in (OrderStatus.FILLED, OrderStatus.PARTIALLY_FILLED):
            self._fees[e.order_id] = self._fees.get(e.order_id, 0) + e.order_fee.value.amount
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
                f"胜率 {len(wins) / len(pnl):.0%}  最差 {min(pnl):,.0f}  最好 {max(pnl):,.0f}"
            )

        self.log(f"=== 账户按 {self._account:,.0f} 算")
        self.log("=== 全部（吃满价差）: " + stats(self._trades, "pnl_fill"))
        self.log("=== 全部（中间价）  : " + stats(self._trades, "pnl_mid"))
        self.log(
            f"=== 价差成本 开 {sum(r['cost_open'] for r in self._trades):,.0f}  "
            f"平 {sum(r['cost_close'] for r in self._trades):,.0f}  "
            f"佣金 {sum(r['fees'] for r in self._trades):,.0f}  "
            f"平均张数 {sum(r['qty'] for r in self._trades) / len(self._trades):.0f}"
        )
        self.log(f"=== 历史过滤跳过: {self._skips}")
        for lo, hi in [(0, 1), (1, 15), (15, 101)]:
            rows = [r for r in self._trades if lo <= r["hist_breach"] < hi]
            if rows:
                self.log(f"=== 历史超隐含 {lo}-{hi}%  fill: {stats(rows, 'pnl_fill')}")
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
            self.log(f"=== 结束时没到期、不在统计里的: {sorted(self._positions)}")
        for r in self._trades:
            self.log(str(r))

        self.set_runtime_statistic("Trades", str(len(self._trades)))
        for k, name in (("pnl_fill", "PnL fill"), ("pnl_mid", "PnL mid")):
            self.set_runtime_statistic(name, f"{sum(r[k] for r in self._trades):,.0f}")

    def on_warmup_finished(self) -> None:
        n = sum(len(h) for h in self._history.values())
        self.log(f"warm-up 完：{len(self._history)} 只票、{n} 次历史财报")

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
