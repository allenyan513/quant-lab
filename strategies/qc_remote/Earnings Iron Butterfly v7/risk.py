# region imports
from AlgorithmImports import *
# endregion

# 4. 风控（Risk Management）：同时最多持有几只铁蝶。
#
# 框架把仓位算出的目标交给 manage_risk；这里返回的目标会覆盖同一个合约的原目标。
# 新建仓的铁蝶按模型预测分从高到低排，放得下的留着；放不下的把四条腿的目标改成 0（还没持有，所以不会下单），
# 标成 rejected。平仓的目标不管（平仓永远放行）。
# 以后要加别的规则（单日总风险、ATM 报价太宽……）也放这里。


class MaxOpenFlies(RiskManagementModel):
    def __init__(self, book, max_open=30):
        super().__init__()
        self.book = book
        self.max_open = max_open

    def manage_risk(self, algorithm, targets) -> List[PortfolioTarget]:
        new = {}
        for t in targets:
            key = self.book.by_symbol.get(t.symbol)
            fly = self.book.flies.get(key) if key else None
            if fly is not None and fly.status == "sized":
                new[fly.key] = fly
        room = self.max_open - len(self.book.with_status("open"))
        overrides = []
        for fly in sorted(new.values(), key=lambda f: f.pred, reverse=True):
            if room > 0:
                room -= 1
                continue
            fly.status = "rejected"
            self.book.skip(None, f"超过同时最多 {self.max_open} 笔")
            overrides += [PortfolioTarget(s, 0) for s in fly.legs.values()]
        return overrides

