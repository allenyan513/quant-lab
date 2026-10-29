# region imports

from AlgorithmImports import *

# endregion

# QuantConnect（LEAN）算法，不是 qf 策略：整份贴进 QC 的 main.py 跑。QC 限 32,000 字节（中文 3 字节一个）。
#
# v5（2026-10-28）照朋友 Google Sheet（option_price_record）的做法，在 v2 上改：
#     成交按中间价（Sheet 每个期权只记一个价，等于没付价差）；另记一份按 bid / ask 成交的盈亏对照。
#     翅膀取最接近跨式的档，一样近取宽的（Sheet：ASML 91.6 → 90，T 0.96 → 1，FCX 3.5 → 4），v2 是向下取。
#     每张最大亏损照 Sheet 的算法：股价高于 K 时再加 (股价 − K)（Sheet 13 笔都对得上，偏保守）。
#     单笔最大亏损 4000、同时最多 10 笔（Sheet 一天做过 9 笔）。
#     选股按大市值（>= 200 亿）+ 成交额 >= 3 亿：Sheet 里最小的票约 350 亿市值，但 HIG、WELL、SPGI
#     的成交额不到 10 亿，v2 的门槛会把它们筛掉。另要求 ATM 两条腿 bid/ask 宽度 <= 中间价的
#     max_atm_spread_pct，报价太宽时按中间价成交不可信。带上 v3 修的两个 bug（改期重复、GOOG/GOOGL）。
# 结果：QC 回测 "Crying Yellow Green Falcon"（1–7 月，holdout 没关跑不到 10 月），239 笔，按中间价成交
#     扣佣金 −43.2k（佣金 20.9k；扣前每笔 −$94，胜率 51%）；按 bid/ask 对照 −414.7k（价差每笔 $1,554）。
#     最好的连续 27 笔（6/16–7/22）每笔 +$1,118，和 Sheet 10 月的 +$1,444 同一量级：好的一段会连着出现。
#
# 财报前卖铁蝶，财报后第一个上午平仓。规则（issue #61）：
#   建仓 / 平仓   bmo：前一交易日 15:30 ET 建仓，财报当天 10:30 平仓
#                 amc：财报当天 15:30 建仓，下一交易日 10:30 平仓
#   到期日        平仓日之后的第一个到期日
#   中间档        最接近股价、call put 都有的行权价 K；隐含波动 = ATM 跨式中间价 / K
#   翅膀          两边都有的档位里，离跨式（美元）最近的宽度 w
#   张数          floor(max_loss_per_trade / 每张最大亏损)，
#                 每张最大亏损 = (w − 中间价净权利金 + max(0, 股价 − K)) × 100
#
# 成交：四条腿各下一张市价单，自定义的 MidFillModel 让它按当时的中间价成交；佣金照 IB 收（QC 自带）。
# pnl_fill = 按中间价成交、扣佣金后的实际回测盈亏；pnl_bidask = 同样的交易如果卖收 bid、买付 ask。
# 本金 25 万只为过 LEAN 的保证金。QC 不给最近 90 天数据，回测到 2026-07-30，跑不到 Sheet 的 10 月。
# 参数都能在 Parameters 面板改。

# 同一只票两次建仓至少隔几天：财报日改期会被当成新事件（v2 的 ORCL、MSTR）
MIN_DAYS_BETWEEN_TRADES = 20


class MidFillModel(ImmediateFillModel):
    """市价单按下单那一刻的中间价成交（照 Sheet 的假设），没有双边报价时退回默认成交"""

    def market_fill(self, asset, order):
        fill = super().market_fill(asset, order)
        if asset.bid_price > 0 and asset.ask_price > 0:
            fill.fill_price = (asset.bid_price + asset.ask_price) / 2
        return fill


class EarningsIronButterfly(QCAlgorithm):
    def initialize(self) -> None:
        self.set_start_date(self._date_param("start", "2026-01-12"))
        self.set_end_date(self._date_param("end", "2026-07-30"))
        self.set_cash(float(self.get_parameter("cash", "250000")))
        self._account = float(self.get_parameter("account", "30000"))  # 只用来算收益率

        self._max_loss_per_trade = float(self.get_parameter("max_loss_per_trade", "4000"))
        self._max_positions = int(self.get_parameter("max_positions", "10"))
        self._min_iv_pct = float(self.get_parameter("min_iv_pct", "0"))  # Sheet 另算了只做 > 4.5 的
        self._min_market_cap = float(self.get_parameter("min_market_cap", "2e10"))
        self._min_dollar_volume = float(self.get_parameter("min_dollar_volume", "3e8"))
        self._max_atm_spread_pct = float(self.get_parameter("max_atm_spread_pct", "10"))
        prepare_h, prepare_m = self._time_param("prepare_time", "15:15")
        entry_h, entry_m = self._time_param("entry_time", "15:30")
        exit_h, exit_m = self._time_param("exit_time", "10:30")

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

        self._events = {}  # ticker -> (财报日, bmo/amc)，只留最新一条
        self._done = set()  # 已处理过的 (ticker, 财报日)
        self._last_open = {}  # ticker -> 最近一次建仓日
        self._large_caps = set()
        self._prepared = {}  # ticker -> 当天准备建仓的事件
        self._positions = {}  # ticker -> 持仓
        self._fees = {}  # order_id -> 佣金
        self._trades = []

        self.universe_settings.resolution = Resolution.DAILY
        self.add_universe(self._select_large_caps)
        self.add_universe(EODHDUpcomingEarnings, self._select_earnings)

        # 建仓前一刻才订阅合约（省分钟数据）
        tr = self.time_rules
        for at, fn in [
            (tr.at(prepare_h, prepare_m), self._prepare),
            (tr.at(exit_h, exit_m), self._exit),
            (tr.at(entry_h, entry_m), self._enter),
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

    # --- 15:15 订阅当天要建仓的合约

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
            last = self._last_open.get(ticker)
            if last and (today - last).days < MIN_DAYS_BETWEEN_TRADES:
                self.log(f"{today} {ticker} {last} 刚做过（财报日 {report_date} 多半是改期），跳过")
                continue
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

        # 翅膀在跨式附近，只订阅股价 ± 跨式（昨收估，多留 20% + 2% 股价）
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
                option.set_fill_model(MidFillModel())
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
                self.log(f"{today} {trade['ticker']} 超过同时最多 {self._max_positions} 笔，跳过")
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
        atm_spread = max(
            (s.ask_price - s.bid_price) / self._mid(s) for s in (calls[k], puts[k])
        )
        if atm_spread * 100 > self._max_atm_spread_pct:
            self.log(f"{self.time.date()} {ticker} ATM 报价宽 {atm_spread:.0%} 中间价，跳过")
            return None
        straddle = self._mid(calls[k]) + self._mid(puts[k])
        iv_pct = straddle / k
        if iv_pct * 100 < self._min_iv_pct:
            self.log(f"{self.time.date()} {ticker} IV {iv_pct:.2%} < {self._min_iv_pct}%，跳过")
            return None

        # 照 Sheet：两边都有的宽度里取离跨式最近的，一样近取宽的（FCX 3.5 → 4，WM 7.5 → 10）
        widths = sorted(
            set(c - k for c in calls if c > k) & set(k - p for p in puts if p < k)
        )
        if not widths:
            self.log(f"{self.time.date()} {ticker} 没有两边对称的翅膀，跳过")
            return None
        w = min(widths, key=lambda x: (abs(x - straddle), -x))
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
        loss_per_contract = round((w - credit_mid + max(0, price - k)) * 100, 2)
        if credit_mid <= 0 or loss_per_contract <= 0:
            self.log(f"{self.time.date()} {ticker} 中间价净权利金 {credit_mid:.2f}（宽度 {w}），跳过")
            return None
        qty = int(self._max_loss_per_trade // loss_per_contract)
        if qty < 1:
            self.log(f"{self.time.date()} {ticker} 每张最大亏损 {loss_per_contract:.0f} 超过上限，跳过")
            return None

        return dict(
            plan,
            price=price,
            strike=k,
            width=w,
            straddle=straddle,
            iv_pct=iv_pct,
            atm_spread=atm_spread,
            legs={name: sec.symbol for name, sec in legs.items()},
            credit_mid=credit_mid,
            credit_bidask=credit_bidask,
            qty=qty,
            loss_per_contract=loss_per_contract,
        )

    def _orders(self, t, sign, tag):
        """四条腿各一张市价单（单腿才走 MidFillModel）；sign = +1 建仓，-1 平仓"""
        side = {"short_call": -1, "short_put": -1, "long_call": 1, "long_put": 1}
        return [
            self.market_order(t["legs"][name], sign * d * t["qty"], tag=f"{tag} {t['ticker']}")
            for name, d in side.items()
        ]

    def _open(self, t) -> bool:
        tickets = self._orders(t, 1, "open")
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
        self._last_open[t["ticker"]] = self.time.date()
        self.log(
            f"OPEN {t['ticker']} {t['when']} S={t['price']:.2f} K={t['strike']} w={t['width']} "
            f"exp={t['expiry'].date()} IV={t['iv_pct']:.2%} n={t['qty']} "
            f"credit mid={t['credit_mid']:.2f} bid-ask={t['credit_bidask']:.2f} "
            f"fill={t['credit_fill']:.2f}"
        )
        return True

    # --- 平仓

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
            # 对照：买回卖出的腿付 ask，卖掉翅膀收 bid
            debit_bidask = (
                secs["short_call"].ask_price
                + secs["short_put"].ask_price
                - secs["long_call"].bid_price
                - secs["long_put"].bid_price
            )
            tickets = self._orders(t, -1, "close")
            for x in tickets:  # 万一没成交，逐腿兜底平掉
                if self.portfolio[x.symbol].invested:
                    self.liquidate(x.symbol, tag=f"close {ticker} fallback")
            debit_fill = (
                sum(x.quantity_filled * x.average_fill_price for x in tickets)
                / t["qty"]
            )
            fees = sum(
                self._fees.get(i, 0) for i in t["order_ids"] + [x.order_id for x in tickets]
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
                "atm_spread_pct": round(t["atm_spread"] * 100, 1),
                "qty": t["qty"],
                "max_loss": round(t["loss_per_contract"] * t["qty"], 2),
                "credit_mid": round(t["credit_mid"], 2),
                "credit_bidask": round(t["credit_bidask"], 2),
                "credit_fill": round(t["credit_fill"], 2),
                "debit_mid": round(debit_mid, 2),
                "debit_bidask": round(debit_bidask, 2),
                "debit_fill": round(debit_fill, 2),
                "fees": round(fees, 2),
                "pnl_fill": round((t["credit_fill"] - debit_fill) * n100 - fees, 2),
                "pnl_bidask": round((t["credit_bidask"] - debit_bidask) * n100 - fees, 2),
            }
            self._trades.append(row)
            del self._positions[ticker]
            self.plot("Trade PnL", "mid fill", row["pnl_fill"])
            self.plot("Trade PnL", "bid/ask", row["pnl_bidask"])
            self.log(
                f"CLOSE {ticker} move={row['move_pct']}% (IV {row['iv_pct']}%) n={t['qty']} "
                f"w={t['width']} credit={row['credit_fill']:.2f} debit={row['debit_fill']:.2f} "
                f"pnl 中间价={row['pnl_fill']:.0f} bid/ask={row['pnl_bidask']:.0f} 佣金={fees:.0f}"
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
        elif e.is_assignment:
            self.log(f"被指派: {e}")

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

        self.log(f"=== 账户按 {self._account:,.0f} 算")
        self.log("=== 按中间价成交（回测结果）: " + stats(self._trades, "pnl_fill"))
        self.log("=== 对照：按 bid / ask 成交  : " + stats(self._trades, "pnl_bidask"))
        self.log(
            f"=== 佣金 {sum(r['fees'] for r in self._trades):,.0f}  "
            f"平均张数 {sum(r['qty'] for r in self._trades) / len(self._trades):.0f}"
        )
        for lo, hi in [(0, 3), (3, 4.5), (4.5, 6), (6, 100)]:
            rows = [r for r in self._trades if lo <= r["iv_pct"] < hi]
            if rows:
                self.log(f"=== IV {lo}-{hi}%  中间价: {stats(rows, 'pnl_fill')}")
        rows = [r for r in self._trades if r["iv_pct"] > 4.5]
        if rows:
            self.log(f"=== 只做 IV > 4.5%（Sheet 的另一栏）: {stats(rows, 'pnl_fill')}")
        breached = [r for r in self._trades if r["move_over_iv"] > 1]
        self.log(f"=== 实际涨跌超过隐含波动的: {len(breached)} / {len(self._trades)}")
        for r in self._trades:
            self.log(str(r))

        self.set_runtime_statistic("Trades", str(len(self._trades)))
        for k, name in (("pnl_fill", "PnL mid fill"), ("pnl_bidask", "PnL bid/ask")):
            self.set_runtime_statistic(name, f"{sum(r[k] for r in self._trades):,.0f}")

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
