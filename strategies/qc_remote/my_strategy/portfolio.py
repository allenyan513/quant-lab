# region imports
from AlgorithmImports import *
# endregion

# 3. 仓位（Portfolio Construction）：每个信号变成"持有多少"。
#
# 股票（tag = "dip"）：分批加，不一次买满。
#   依据：你每笔中位 $1,057（净值的 0.7%），127 次加仓一半在成本价下、一半在上——一笔一笔往上叠。
#   目标权重 = 现在的权重 + 一笔（Insight.weight，默认 1%），最多 max_name（10%）。
# 股票（FLAT）：目标 0。
# 看跌期权（tag = "put"，DOWN）：张数 = round(put_notional × 净值 / (行权价 × 100))，至少 1 张。
#   依据：你现在 4 张看跌期权的名义金额各是净值的 17%–47%（AVGO 2×330、GEV 1×750、GOOG 2×310、PEP 2×135），
#   默认 put_notional = 0.35。合起来 1.45 倍净值——这是保证金账户，风险在 risk.py 的总量上限。
# 看跌期权（FLAT）：目标 0（买回）。
# 现金（cash_etf，默认 SGOV）：每天 decision_time 之后第一次调用时，把它调到 1 − cash_buffer − 股票权重，
#   偏离超过 cash_band 才动。依据：你约 25% 的净值放在 SGOV 和两张国债里——在这里是"没买股票的钱"自动停在 SGOV。


class LotSizing(PortfolioConstructionModel):
    def __init__(self, book, max_name=0.10, put_notional=0.35, cash_buffer=0.02, cash_band=0.02, decision_time=(10, 0)):
        super().__init__()
        self.book = book
        self.max_name = max_name
        self.put_notional = put_notional
        self.cash_buffer = cash_buffer
        self.cash_band = cash_band
        self.decision_time = decision_time
        self.cash_day = None

    def create_targets(self, algorithm, insights) -> List[PortfolioTarget]:
        nav = algorithm.portfolio.total_portfolio_value
        if nav <= 0:
            return []
        targets = []
        stock_w = self._stock_weight(algorithm, nav)
        for insight in insights:
            s = insight.symbol
            if s.security_type == SecurityType.OPTION:
                targets += self._put_target(algorithm, insight, nav)
                continue
            now_w = algorithm.portfolio[s].holdings_value / nav
            if insight.direction == InsightDirection.FLAT:
                targets.append(PortfolioTarget(s, 0))
                stock_w -= now_w
            elif insight.direction == InsightDirection.UP and insight.tag == "dip":
                new_w = min(now_w + (insight.weight or 0), self.max_name)
                if new_w > now_w + 1e-6:
                    t = PortfolioTarget.percent(algorithm, s, new_w)
                    if t is not None:
                        targets.append(t)
                        stock_w += new_w - now_w
                        self.book.count("股票: 加一笔")
        targets += self._cash_target(algorithm, nav, stock_w)
        return targets

    def _put_target(self, algorithm, insight, nav) -> list:
        p = self.book.puts.get(insight.symbol)
        if p is None:
            return []
        if insight.direction == InsightDirection.FLAT:
            return [PortfolioTarget(p.contract, 0)]
        if p.status != "signaled":
            return []
        p.qty = max(1, round(self.put_notional * nav / (p.strike * 100)))
        p.status = "sized"
        return [PortfolioTarget(p.contract, -p.qty)]

    def _cash_target(self, algorithm, nav, stock_w) -> list:
        """没买股票的钱停在现金 ETF；每天只调一次（decision_time 之后），偏离不大不动"""
        now = algorithm.time
        if (now.hour, now.minute) < self.decision_time or now.date() == self.cash_day:
            return []
        self.cash_day = now.date()
        cash = self.book.cash_symbol
        want = max(0.0, 1 - self.cash_buffer - stock_w)
        have = algorithm.portfolio[cash].holdings_value / nav
        if abs(want - have) < self.cash_band:
            return []
        t = PortfolioTarget.percent(algorithm, cash, want)
        return [t] if t is not None else []

    def _stock_weight(self, algorithm, nav) -> float:
        return sum(h.holdings_value for h in algorithm.portfolio.values()
                   if h.invested and h.symbol.security_type == SecurityType.EQUITY
                   and h.symbol.value != self.book.cash_etf) / nav
