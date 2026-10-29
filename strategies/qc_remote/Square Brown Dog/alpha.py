# region imports
from AlgorithmImports import *
from fly import LEG_SIDES, mid
# endregion

# 2. 信号（Alpha）：什么时候、卖哪只铁蝶；什么时候平。
#
# 框架每根分钟线都会调 update，这里只在两个时刻做事：
#   建仓时刻（默认 15:30）：今天建仓、已订阅好合约的铁蝶，用当时的报价选中间档 K 和翅膀 w，
#     每只铁蝶发 4 条 Insight（卖出的两条腿看跌 DOWN、买入的翅膀看涨 UP），有效期到平仓那一刻，
#     tag = Fly.key，后面三个部分靠 tag 在账本里找到这只铁蝶。按模型预测分从高到低发。
#   平仓时刻（默认 10:30）：平仓日到了的铁蝶，先记下这一刻四条腿的中间价和 bid/ask（算对照盈亏用），
#     再发 4 条 FLAT Insight，仓位那边会把目标改成 0。
#
# 选行权价、翅膀的规则同 v5 / v6：K = call put 都有、最接近股价的行权价；w = 两边都有的宽度里离 ATM 跨式
# 中间价最近的，一样近取宽的；中间价净权利金 <= 0 的不做。ATM 报价宽度超过 max_atm_spread_pct 的不做
# （v8 起默认 10：ATM 两条腿 bid/ask 宽度不超过中间价的 10%；v7 是 100 = 不过滤）。


class ModelPickAlpha(AlphaModel):
    def __init__(self, book, entry_time=(15, 30), exit_time=(10, 30), max_atm_spread_pct=10.0):
        self.book = book
        self.entry_time = entry_time
        self.exit_time = exit_time
        self.max_atm_spread_pct = max_atm_spread_pct

    def update(self, algorithm, data) -> List[Insight]:
        now = (algorithm.time.hour, algorithm.time.minute)
        insights = []
        if now == self.exit_time:
            insights += self._close_signals(algorithm)
        if now == self.entry_time:
            insights += self._open_signals(algorithm)
        return insights

    # --- 建仓

    def _open_signals(self, algorithm) -> list:
        today = algorithm.time.date()
        flies = [f for f in self.book.with_status("prepared") if f.entry_date == today]
        insights = []
        for fly in sorted(flies, key=lambda f: f.pred, reverse=True):
            if not self._choose_strikes(algorithm, fly):
                continue
            fly.status = "signaled"
            # 有效期到平仓日的 10:30
            exit_at = datetime.combine(fly.exit_date, datetime.min.time()).replace(
                hour=self.exit_time[0], minute=self.exit_time[1])
            period = exit_at - algorithm.time
            for name, side in LEG_SIDES.items():
                direction = InsightDirection.UP if side > 0 else InsightDirection.DOWN
                insights.append(Insight.price(fly.legs[name], period, direction, None, None, None, None, fly.key))
        return insights

    def _choose_strikes(self, algorithm, fly) -> bool:
        book = self.book
        price = algorithm.securities[fly.equity].price
        calls, puts = {}, {}
        for s in fly.contracts:
            sec = algorithm.securities[s]
            if sec.bid_price <= 0 or sec.ask_price <= 0:
                continue
            (calls if s.id.option_right == OptionRight.CALL else puts)[s.id.strike_price] = sec
        both = sorted(set(calls) & set(puts))
        if price <= 0 or not both:
            book.skip(fly, "建仓时没有报价")
            return False

        k = min(both, key=lambda x: abs(x - price))
        atm_spread = max((s.ask_price - s.bid_price) / mid(s) for s in (calls[k], puts[k]))
        if atm_spread * 100 > self.max_atm_spread_pct:
            book.skip(fly, "ATM 报价太宽")
            return False
        straddle = mid(calls[k]) + mid(puts[k])

        # 两边都有的宽度里取离跨式最近的，一样近取宽的（FCX 3.5 → 4，WM 7.5 → 10）
        widths = sorted(set(c - k for c in calls if c > k) & set(k - p for p in puts if p < k))
        if not widths:
            book.skip(fly, "没有两边对称的翅膀")
            return False
        w = min(widths, key=lambda x: (abs(x - straddle), -x))
        legs = {"short_call": calls[k], "short_put": puts[k], "long_call": calls[k + w], "long_put": puts[k - w]}

        credit_mid = round(mid(legs["short_call"]) + mid(legs["short_put"])
                           - mid(legs["long_call"]) - mid(legs["long_put"]), 2)
        credit_bidask = round(legs["short_call"].bid_price + legs["short_put"].bid_price
                              - legs["long_call"].ask_price - legs["long_put"].ask_price, 2)
        # 每张最大亏损照朋友 Sheet：股价高于 K 时再加 (股价 − K)，偏保守
        loss_per_contract = round((w - credit_mid + max(0, price - k)) * 100, 2)
        if credit_mid <= 0 or loss_per_contract <= 0:
            book.skip(fly, "中间价净权利金 <= 0")
            return False

        book.set_legs(fly, {name: sec.symbol for name, sec in legs.items()})
        fly.price, fly.strike, fly.width, fly.straddle, fly.atm_spread = price, k, w, straddle, atm_spread
        fly.credit_mid, fly.credit_bidask, fly.loss_per_contract = credit_mid, credit_bidask, loss_per_contract
        return True

    # --- 平仓

    def _close_signals(self, algorithm) -> list:
        today = algorithm.time.date()
        insights = []
        for fly in self.book.with_status("open"):
            if fly.exit_date > today:
                continue
            secs = {name: algorithm.securities[s] for name, s in fly.legs.items()}
            fly.debit_mid = (mid(secs["short_call"]) + mid(secs["short_put"])
                             - mid(secs["long_call"]) - mid(secs["long_put"]))
            # 对照：买回卖出的腿付 ask，卖掉翅膀收 bid
            fly.debit_bidask = (secs["short_call"].ask_price + secs["short_put"].ask_price
                                - secs["long_call"].bid_price - secs["long_put"].bid_price)
            fly.status = "closing"
            for s in fly.legs.values():
                insights.append(Insight.price(s, timedelta(minutes=1), InsightDirection.FLAT,
                                              None, None, None, None, fly.key))
        return insights
