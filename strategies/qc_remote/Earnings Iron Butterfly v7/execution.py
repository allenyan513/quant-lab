# region imports
from AlgorithmImports import *
from fly import LEG_SIDES
# endregion

# 5. 执行（Execution）：把目标变成订单。
#
# 每条腿下一张市价单（单腿市价单才会走 MidFillModel，按中间价成交），数量 = 目标 − 已持有。
# 按铁蝶分组处理：
#   建仓（sized）：四条腿都成交才算 open，记下实际收到的权利金；有一条没成交就把已成交的腿平掉，标 failed。
#   平仓（closing）：万一有腿没平掉，逐腿兜底平；然后账本记一行盈亏（FlyBook.record_close）。
# 风控砍掉的（rejected）目标是 0、也没持有，不会下单。


class LegMarketExecution(ExecutionModel):
    def __init__(self, book):
        super().__init__()
        self.book = book

    def execute(self, algorithm, targets) -> None:
        by_fly = {}
        for t in targets:
            key = self.book.by_symbol.get(t.symbol)
            if key in self.book.flies:
                by_fly.setdefault(key, {})[t.symbol] = t
        for key, ts in by_fly.items():
            fly = self.book.flies[key]
            if fly.status == "sized":
                self._open(algorithm, fly, ts)
            elif fly.status == "closing":
                self._close(algorithm, fly, ts)

    def _orders(self, algorithm, fly, ts, tag):
        tickets = []
        for name in LEG_SIDES:  # 固定顺序：卖 call、卖 put、买 call 翅膀、买 put 翅膀
            s = fly.legs[name]
            if s not in ts:
                continue
            q = ts[s].quantity - algorithm.portfolio[s].quantity
            if q != 0:
                tickets.append(algorithm.market_order(s, q, tag=f"{tag} {fly.ticker}"))
        return tickets

    def _open(self, algorithm, fly, ts) -> None:
        tickets = self._orders(algorithm, fly, ts, "open")
        if len(tickets) < 4 or not all(x.status == OrderStatus.FILLED for x in tickets):
            for x in tickets:
                if algorithm.portfolio[x.symbol].invested:
                    algorithm.liquidate(x.symbol)
            fly.status = "failed"
            self.book.skip(None, "建仓没有全部成交")
            return
        fly.status = "open"
        fly.entry_time = algorithm.time
        fly.credit_fill = -sum(x.quantity_filled * x.average_fill_price for x in tickets) / fly.qty
        fly.order_ids = [x.order_id for x in tickets]
        self.book.last_open[fly.ticker] = algorithm.time.date()

    def _close(self, algorithm, fly, ts) -> None:
        tickets = self._orders(algorithm, fly, ts, "close")
        for s in fly.legs.values():  # 万一没成交，逐腿兜底平掉
            if algorithm.portfolio[s].invested:
                algorithm.liquidate(s, tag=f"close {fly.ticker} fallback")
        row = self.book.record_close(algorithm, fly, tickets)
        algorithm.plot("Trade PnL", "mid fill", row["pnl_fill"])
        algorithm.plot("Trade PnL", "bid/ask", row["pnl_bidask"])
        # 日志只记盈亏（回测结果），不记股价、报价（QC 条款：数据值不出云）
        algorithm.log(f"CLOSE {fly.ticker} {fly.report_date} n={fly.qty} rank={fly.pred_rank:.2f} "
                      f"pnl 中间价={row['pnl_fill']:.0f} bid/ask={row['pnl_bidask']:.0f}")

