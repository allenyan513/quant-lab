# region imports
from AlgorithmImports import *
from book import mid
# endregion

# 4. 风控（Risk Management）：仓位算出的目标在这里过一遍上限；返回的目标覆盖同一个证券的原目标。
#
#   a. 单只股票 <= max_name（10%）。依据：你现在 MSFT / GOOG / TSLA / AMZN / NVDA 各占净值 8–10%。
#   b. 股票合计 <= stock_share（75%），超了的新加仓砍掉。依据：约 25% 放在 SGOV 和国债。
#   c. 看跌期权名义金额合计 <= max_put_notional（1.5 倍净值），放不下的新卖出砍掉（rejected）。
#      依据：你现在 4 张的名义金额合计约 1.45 倍净值。
#   d. 看跌期权止损：中间价 >= put_stop × 卖出价 → 买回（stop）。每 30 分钟查一次。
#      依据：你亏着买回的几张（CRCL 8.00 → 14.17、SOFI 1.35 → 2.38）都在 1.75 倍左右。
#   e. 股票止损：浮亏 >= stock_stop → 卖出。默认 0 = 关。你亏着卖出的中位是 −5.5%，但卖得不规律，
#      而且在研究里固定规则没测过，先不默认打开。
# 平仓的目标（0）永远放行。


class AllenLimits(RiskManagementModel):
    def __init__(self, book, max_name=0.10, stock_share=0.75, max_put_notional=1.5, put_stop=1.75, stock_stop=0.0):
        super().__init__()
        self.book = book
        self.max_name = max_name
        self.stock_share = stock_share
        self.max_put_notional = max_put_notional
        self.put_stop = put_stop
        self.stock_stop = stock_stop

    def manage_risk(self, algorithm, targets) -> List[PortfolioTarget]:
        nav = algorithm.portfolio.total_portfolio_value
        if nav <= 0:
            return []
        out = []
        stock_value = sum(h.holdings_value for h in algorithm.portfolio.values()
                          if h.invested and self._is_stock(h.symbol))
        put_notional = sum(p.strike * 100 * p.qty for p in self.book.with_status("open", "closing"))
        for t in targets:
            s = t.symbol
            held = algorithm.portfolio[s].quantity
            if t.quantity == 0:
                continue
            if self._is_stock(s) and t.quantity > held:
                price = algorithm.securities[s].price
                if price <= 0:
                    continue
                cap_q = int(self.max_name * nav / price)                                         # a
                room_q = int(max(0.0, self.stock_share * nav - stock_value) / price) + max(held, 0)  # b
                q = min(t.quantity, cap_q, room_q)
                if q < t.quantity:
                    out.append(PortfolioTarget(s, max(q, held)))
                    self.book.count("风控: 股票加仓被砍")
                stock_value += (max(q, held) - held) * price
            elif s.security_type == SecurityType.OPTION:                                           # c
                p = self.book.puts.get(s)
                if p is not None and p.status == "sized":
                    if put_notional + p.strike * 100 * p.qty > self.max_put_notional * nav:
                        p.status = "rejected"
                        self.book.count("风控: 看跌期权超总量")
                        out.append(PortfolioTarget(s, 0))
                    else:
                        put_notional += p.strike * 100 * p.qty
        if algorithm.time.minute % 30 == 0:
            out += self._stops(algorithm)
        return out

    def _stops(self, algorithm) -> list:
        out = []
        for p in self.book.with_status("open"):                                                    # d
            if not algorithm.portfolio[p.contract].invested:
                continue
            if mid(algorithm.securities[p.contract]) >= self.put_stop * p.premium > 0:
                p.status, p.reason = "closing", "stop"
                out.append(PortfolioTarget(p.contract, 0))
        if self.stock_stop > 0:                                                                     # e
            for h in algorithm.portfolio.values():
                if h.invested and self._is_stock(h.symbol) and h.unrealized_profit_percent <= -self.stock_stop:
                    out.append(PortfolioTarget(h.symbol, 0))
                    self.book.count("风控: 股票止损")
        return out

    def _is_stock(self, s) -> bool:
        return s.security_type == SecurityType.EQUITY and s.value != self.book.cash_etf
