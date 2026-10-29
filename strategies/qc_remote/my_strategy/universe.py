# region imports
from AlgorithmImports import *
# endregion

# 1. 选股（Universe Selection）：每月初选市值最大的 top_n 家美股公司。
#
# 依据（IBKR 成交 2025-10 → 2026-10）：你买的股票中位市值约 3760 亿美元，在当天市值前 1000 家里排第 97 百分位；
# 用决策树区分"你买了 / 没买"的股票·日，几乎只按市值分——56% 的买入日落在 3200 亿美元以上那一档。
# 所以股票池就是"最大的那 25 家"，不看行业、不看估值。
#
# 规则：
#   - 每月第一个交易日换一次，月中不变（返回 Universe.UNCHANGED）
#   - 有基本面数据、股价 > min_price、有市值
#   - 同一家公司的两种股（GOOG / GOOGL）只留一个：先看 Morningstar 的 is_primary_share，再按市值去重
#   - max_book_to_market > 0 时去掉账面市值比高于它的（偏成长：你买的账面市值比在第 23 百分位）。默认 0 = 不过滤，
#     因为你也拿着 WMT、PEP、EOG、SLB 这类非成长股


class MegaCapUniverse(FundamentalUniverseSelectionModel):
    def __init__(self, algorithm, book, top_n=25, min_price=5.0, max_book_to_market=0.0):
        super().__init__(self.select_top)
        self.algo = algorithm
        self.book = book
        self.top_n = top_n
        self.min_price = min_price
        self.max_book_to_market = max_book_to_market
        self.month = None

    def select_top(self, fundamental: List[Fundamental]) -> List[Symbol]:
        month = (self.algo.time.year, self.algo.time.month)
        if month == self.month:
            return Universe.UNCHANGED
        rows = [f for f in fundamental if f.has_fundamental_data and f.price > self.min_price and f.market_cap > 0]
        rows.sort(key=lambda f: f.market_cap, reverse=True)
        picked, seen_caps = [], set()
        for f in rows:
            if not _is_primary(f):
                continue
            cap_key = round(f.market_cap / 1e8)  # 同一家公司的两种股报同一个公司市值
            if cap_key in seen_caps:
                continue
            if self.max_book_to_market > 0:
                pb = f.valuation_ratios.pb_ratio
                if pb <= 0 or 1 / pb > self.max_book_to_market:
                    continue
            seen_caps.add(cap_key)
            picked.append(f.symbol)
            if len(picked) == self.top_n:
                break
        self.month = month
        self.book.members = set(picked)
        return picked


def _is_primary(f) -> bool:
    try:
        return bool(f.security_reference.is_primary_share)
    except Exception:
        return True  # 没有这个字段就不靠它，只按市值去重
