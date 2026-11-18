# region imports

from AlgorithmImports import *

# endregion

# QuantConnect（LEAN）算法，不是 qf 策略：整份贴进 QC 的 main.py 跑。QC 限 32,000 字节（中文 3 字节一个）。
#
# v6（2026-10-29）在 v5 上改：只做模型挑中的事件，用真实分钟报价检验 earnings_model_v1 的样本外结果。
#     事件来源：ObjectStore 的 earnings_ml/oos_preds_v1.csv（Square Brown Dog 项目 earnings_model_v1.ipynb
#     按季度滚动训练得到的样本外预测，2024Q1–2026Q2，4,353 个事件）。键 = 证券 ID|财报日，和数据集一致。
#     挑法用参数 select：rank（季度内预测排名 > min_rank，默认 0.8 即前 20%）、pred（预测值 > min_pred）、
#     all（文件里的事件全做，作对照）。
#     不再自己按市值 / 成交额选股（数据集已经只含 >= 200 亿市值），ATM 报价宽度过滤默认关掉（100），
#     只记录不跳过，好和模型的口径一致。同时最多 30 笔（财报季一天可能挑中十几只）。
#     QC 条款不许把数据值写进日志：日志只记盈亏和汇总，逐笔明细（含报价）存 ObjectStore
#     earnings_ml/v6_trades_<select>.csv，在研究节点里分析。
#     注意口径差别：数据集是 E 收盘建仓、R 收盘平仓；这里照 v5 是 15:30 建仓、R 的 10:30 平仓
#     （exit_time 改成 15:45 就接近 R 收盘）。
# 结果：还没跑。
#
# 财报前卖铁蝶，财报后平仓。规则（issue #61，同 v5）：
#   建仓 / 平仓   bmo：前一交易日 15:30 ET 建仓，财报当天 exit_time 平仓
#                 amc：财报当天 15:30 建仓，下一交易日 exit_time 平仓
#   到期日        平仓日之后的第一个到期日
#   中间档        最接近股价、call put 都有的行权价 K；隐含波动 = ATM 跨式中间价 / K
#   翅膀          两边都有的档位里，离跨式（美元）最近的宽度 w，一样近取宽的
#   张数          floor(max_loss_per_trade / 每张最大亏损)，
#                 每张最大亏损 = (w − 中间价净权利金 + max(0, 股价 − K)) × 100
#
# 成交：四条腿各下一张市价单，MidFillModel 让它按当时的中间价成交；佣金照 IB 收（QC 自带）。
# pnl_fill = 按中间价成交、扣佣金后的回测盈亏；pnl_bidask = 同样的交易如果卖收 bid、买付 ask。
# 本金 25 万只为过 LEAN 的保证金。QC 不给最近 90 天数据，回测到 2026-07-30。参数都能在 Parameters 面板改。

# 同一只票两次建仓至少隔几天：财报日改期会被当成新事件（v2 的 ORCL、MSTR）
MIN_DAYS_BETWEEN_TRADES = 20
PREDS_KEY = "earnings_ml/oos_preds_v1.csv"


class MidFillModel(ImmediateFillModel):
    """市价单按下单那一刻的中间价成交（照 Sheet 的假设），没有双边报价时退回默认成交"""

    def market_fill(self, asset, order):
        fill = super().market_fill(asset, order)
        if asset.bid_price > 0 and asset.ask_price > 0:
            fill.fill_price = (asset.bid_price + asset.ask_price) / 2
        return fill


class EarningsIronButterfly(QCAlgorithm):
    def initialize(self) -> None:
        self.set_start_date(self._date_param("start", "2024-01-01"))
        self.set_end_date(self._date_param("end", "2026-07-30"))
        self.set_cash(float(self.get_parameter("cash", "250000")))

        self._max_loss_per_trade = float(self.get_parameter("max_loss_per_trade", "4000"))
        self._max_positions = int(self.get_parameter("max_positions", "30"))
        self._max_atm_spread_pct = float(self.get_parameter("max_atm_spread_pct", "100"))
        self._select = self.get_parameter("select", "rank")
        self._min_rank = float(self.get_parameter("min_rank", "0.8"))
        self._min_pred = float(self.get_parameter("min_pred", "0.1"))
        prepare_h, prepare_m = self._time_param("prepare_time", "15:15")
        entry_h, entry_m = self._time_param("entry_time", "15:30")
        exit_h, exit_m = self._time_param("exit_time", "10:30")

        self._picks = self._load_picks()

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

        self._events = {}  # ticker -> (财报日, bmo/amc, key)，只留最新一条
        self._done = set()  # 已处理过的 (ticker, 财报日)
        self._last_open = {}  # ticker -> 最近一次建仓日
        self._prepared = {}  # ticker -> 当天准备建仓的事件
        self._positions = {}  # ticker -> 持仓
        self._fees = {}  # order_id -> 佣金
        self._trades = []
        self._skips = {}  # 跳过原因 -> 次数

        self.universe_settings.resolution = Resolution.DAILY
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

    # --- 模型挑中的事件

    def _load_picks(self):
        if not self.object_store.contains_key(PREDS_KEY):
            raise ValueError(f"ObjectStore 里没有 {PREDS_KEY}：先在 Square Brown Dog 跑 earnings_model_v1.ipynb")
        lines = self.object_store.read(PREDS_KEY).strip().split("\n")
        cols = lines[0].split(",")
        i_key, i_pred, i_rank = cols.index("key"), cols.index("pred"), cols.index("pred_rank")
        picks, n_all = {}, 0
        for line in lines[1:]:
            v = line.split(",")
            n_all += 1
            pred, rank = float(v[i_pred]), float(v[i_rank])
            if (
                self._select == "all"
                or (self._select == "rank" and rank > self._min_rank)
                or (self._select == "pred" and pred > self._min_pred)
            ):
                picks[v[i_key]] = (pred, rank)
        if self._select not in ("all", "rank", "pred"):
            raise ValueError(f"select 只能是 all / rank / pred，不是 {self._select!r}")
        self.log(f"模型样本外事件 {n_all} 个，按 select={self._select} 挑中 {len(picks)} 个")
        return picks

    # --- 财报日历

    def _select_earnings(self, earnings: List[EODHDUpcomingEarnings]) -> List[Symbol]:
        for e in earnings:
            if e.report_time == EODHD.ReportTime.BEFORE_MARKET:
                when = "bmo"
            elif e.report_time == EODHD.ReportTime.AFTER_MARKET:
                when = "amc"
            else:
                continue
            report_date = e.report_date.date()
            key = f"{e.symbol.id}|{report_date}"
            if key in self._picks:
                self._events[e.symbol.value] = (report_date, when, key)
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
        for ticker, (report_date, when, key) in list(self._events.items()):
            if (ticker, report_date) in self._done or ticker in self._positions:
                continue
            entry_date, exit_date = self._schedule_for(report_date, when)
            if entry_date != today:
                continue
            self._done.add((ticker, report_date))
            last = self._last_open.get(ticker)
            if last and (today - last).days < MIN_DAYS_BETWEEN_TRADES:
                self._skip("20 天内做过")
                continue
            try:
                plan = self._subscribe(ticker, exit_date)
            except Exception as err:
                self._skip(f"订阅失败 {type(err).__name__}")
                continue
            if plan:
                pred, rank = self._picks[key]
                plan.update(
                    ticker=ticker, key=key, pred=pred, pred_rank=rank, report_date=report_date,
                    when=when, entry_date=entry_date, exit_date=exit_date,
                )
                self._prepared[ticker] = plan

    def _subscribe(self, ticker, exit_date):
        equity = self.add_equity(
            ticker, Resolution.MINUTE, data_normalization_mode=DataNormalizationMode.RAW
        )
        price = equity.price
        if price <= 0:
            self._skip("没有股价")
            return None
        chain = [
            c for c in self.option_chain(equity.symbol) if c.expiry.date() > exit_date
        ]
        if not chain:
            self._skip("没有平仓日之后到期的期权")
            return None
        expiry = min(c.expiry for c in chain)
        chain = [c for c in chain if c.expiry == expiry]

        # 翅膀在跨式附近，只订阅股价 ± 跨式（昨收估，多留 20% + 2% 股价）
        calls = {c.strike: c for c in chain if c.right == OptionRight.CALL}
        puts = {c.strike: c for c in chain if c.right == OptionRight.PUT}
        both = sorted(set(calls) & set(puts))
        if not both:
            self._skip("没有 call put 都有的行权价")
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
        if not self._hours.is_open(self.time, False):
            self._skip("提前收市日", len(self._prepared))
            return

        candidates = [t for t in (self._build(p) for p in self._prepared.values()) if t]
        # 挤不下时先做模型分高的
        candidates.sort(key=lambda t: t["pred"], reverse=True)
        for trade in candidates:
            if len(self._positions) >= self._max_positions:
                self._skip(f"超过同时最多 {self._max_positions} 笔")
            elif not self._open(trade):
                self._skip("建仓没有全部成交")

    def _build(self, plan):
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
            self._skip("建仓时没有报价")
            return None

        k = min(both, key=lambda x: abs(x - price))
        atm_spread = max(
            (s.ask_price - s.bid_price) / self._mid(s) for s in (calls[k], puts[k])
        )
        if atm_spread * 100 > self._max_atm_spread_pct:
            self._skip("ATM 报价太宽")
            return None
        straddle = self._mid(calls[k]) + self._mid(puts[k])

        # 两边都有的宽度里取离跨式最近的，一样近取宽的（FCX 3.5 → 4，WM 7.5 → 10）
        widths = sorted(
            set(c - k for c in calls if c > k) & set(k - p for p in puts if p < k)
        )
        if not widths:
            self._skip("没有两边对称的翅膀")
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
            self._skip("中间价净权利金 <= 0")
            return None
        qty = int(self._max_loss_per_trade // loss_per_contract)
        if qty < 1:
            self._skip("每张最大亏损超过上限")
            return None

        return dict(
            plan,
            price=price,
            strike=k,
            width=w,
            straddle=straddle,
            iv_pct=straddle / k,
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
            max_loss = t["loss_per_contract"] * t["qty"]
            row = {
                "key": t["key"],
                "ticker": ticker,
                "report_date": str(t["report_date"]),
                "when": t["when"],
                "pred": round(t["pred"], 4),
                "pred_rank": round(t["pred_rank"], 4),
                "entry": str(t["entry_time"]),
                "exit": str(self.time),
                "expiry": str(t["expiry"].date()),
                "S_entry": round(t["price"], 2),
                "S_exit": round(exit_price, 2),
                "K": t["strike"],
                "width": t["width"],
                "iv_pct": round(t["iv_pct"] * 100, 2),
                "move_pct": round(move * 100, 2),
                "atm_spread_pct": round(t["atm_spread"] * 100, 1),
                "qty": t["qty"],
                "max_loss": round(max_loss, 2),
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
            # 日志只记盈亏（回测结果），不记股价、报价（QC 条款：数据值不出云）
            self.log(
                f"CLOSE {ticker} {t['report_date']} n={t['qty']} rank={t['pred_rank']:.2f} "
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
        for ticker, ev in list(self._events.items()):
            if ev[0] < today - timedelta(days=5):
                del self._events[ticker]

    def _unsubscribe(self, plan) -> None:
        for s in plan["contracts"]:
            if not self.portfolio[s].invested:
                self.remove_option_contract(s)
        if not self.portfolio[plan["equity"]].invested and plan["equity"] != self._spy:
            self.remove_security(plan["equity"])

    def _skip(self, reason, n=1) -> None:
        self._skips[reason] = self._skips.get(reason, 0) + n

    def on_order_event(self, order_event: OrderEvent) -> None:
        e = order_event
        if e.status in (OrderStatus.FILLED, OrderStatus.PARTIALLY_FILLED):
            self._fees[e.order_id] = self._fees.get(e.order_id, 0) + e.order_fee.value.amount
        elif e.is_assignment:
            self.log(f"被指派: {e.symbol.value}")

    def on_end_of_algorithm(self) -> None:
        self.log(f"=== select={self._select} 挑中 {len(self._picks)} 个，成交 {len(self._trades)} 笔")
        self.log(f"=== 跳过: {self._skips}")
        if not self._trades:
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

        self.log("=== 按中间价成交（回测结果）: " + stats(self._trades, "pnl_fill"))
        self.log("=== 对照：按 bid / ask 成交  : " + stats(self._trades, "pnl_bidask"))
        self.log(
            f"=== 佣金 {sum(r['fees'] for r in self._trades):,.0f}  "
            f"平均张数 {sum(r['qty'] for r in self._trades) / len(self._trades):.0f}"
        )
        for y in sorted({r["report_date"][:4] for r in self._trades}):
            rows = [r for r in self._trades if r["report_date"][:4] == y]
            self.log(f"=== {y} 中间价: {stats(rows, 'pnl_fill')}")
            self.log(f"=== {y} bid/ask: {stats(rows, 'pnl_bidask')}")
        for lo, hi in [(0, 0.5), (0.5, 0.8), (0.8, 0.9), (0.9, 1.01)]:
            rows = [r for r in self._trades if lo <= r["pred_rank"] < hi]
            if rows:
                self.log(f"=== 预测排名 {lo}-{hi} 中间价: {stats(rows, 'pnl_fill')}")

        # 逐笔明细（含报价）只存 ObjectStore，在研究节点里分析
        cols = list(self._trades[0].keys())
        text = "\n".join([",".join(cols)] + [",".join(str(r[c]) for c in cols) for r in self._trades])
        self.object_store.save(f"earnings_ml/v6_trades_{self._select}.csv", text)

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
