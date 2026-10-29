# region imports
from AlgorithmImports import *
from fly import Fly, MidFillModel
# endregion

# 1. 选股（Universe Selection）：做哪些财报、哪天订阅哪些合约。
#
# 为什么不是 UniverseSelectionModel 的子类：EODHD 财报日历是另类数据的 universe，QC 自己的框架示例
# （EODHD Upcoming Earnings 文档的 Framework Algorithm Example）也是在 initialize 里用
# add_universe(EODHDUpcomingEarnings, 选股函数) 注册的。所以这里是一个普通类，main.py 把它的 select 交给
# add_universe，再用定时事件在 15:15 调 prepare、16:05 调 cleanup。
#
# 规则（同 v6）：只做模型样本外预测文件里被挑中的事件；bmo 前一交易日建仓、财报当天平仓，amc 财报当天建仓、
# 下一交易日平仓；到期日 = 平仓日之后的第一个；同一只票 20 天内只做一次（财报改期会被当成新事件）。

MIN_DAYS_BETWEEN_TRADES = 20


def load_picks(algorithm, key: str, select: str, min_rank: float, min_pred: float) -> dict:
    """读模型的样本外预测（earnings_model_vN.ipynb 存的 csv），返回 {事件 key: (预测值, 当季排名)}"""
    if select not in ("all", "rank", "pred"):
        raise ValueError(f"select 只能是 all / rank / pred，不是 {select!r}")
    if not algorithm.object_store.contains_key(key):
        raise ValueError(f"ObjectStore 里没有 {key}：先在 Square Brown Dog 跑对应的 earnings_model notebook")
    lines = algorithm.object_store.read(key).strip().split("\n")
    cols = lines[0].split(",")
    i_key, i_pred, i_rank = cols.index("key"), cols.index("pred"), cols.index("pred_rank")
    picks = {}
    for line in lines[1:]:
        v = line.split(",")
        pred, rank = float(v[i_pred]), float(v[i_rank])
        if select == "all" or (select == "rank" and rank > min_rank) or (select == "pred" and pred > min_pred):
            picks[v[i_key]] = (pred, rank)
    algorithm.log(f"模型样本外事件 {len(lines) - 1} 个，按 select={select} 挑中 {len(picks)} 个")
    return picks


class EarningsPicksUniverse:
    def __init__(self, algorithm, book, picks: dict, hours):
        self.algo = algorithm
        self.book = book
        self.picks = picks
        self.hours = hours  # 交易所时间表（从 SPY 拿），用来找前后交易日、判断提前收市
        self.events = {}   # ticker -> (财报日, bmo/amc, key)，只留最新一条
        self.done = set()  # 已处理过的 (ticker, 财报日)

    # --- 每天：EODHD 日历里哪些是模型挑中的

    def select(self, earnings: List[EODHDUpcomingEarnings]) -> List[Symbol]:
        for e in earnings:
            if e.report_time == EODHD.ReportTime.BEFORE_MARKET:
                when = "bmo"
            elif e.report_time == EODHD.ReportTime.AFTER_MARKET:
                when = "amc"
            else:
                continue
            report_date = e.report_date.date()
            key = f"{e.symbol.id}|{report_date}"
            if key in self.picks:
                self.events[e.symbol.value] = (report_date, when, key)
        return []  # 股票和期权合约在 prepare 里按需订阅

    def schedule_for(self, report_date, when):
        """返回 (建仓日, 平仓日)"""
        if when == "bmo":
            return self.hours.get_previous_trading_day(report_date).date(), report_date
        return report_date, self.hours.get_next_trading_day(report_date).date()

    # --- 15:15：今天要建仓的事件，订阅股票和平仓日之后第一个到期日的合约

    def prepare(self) -> None:
        algo, today = self.algo, self.algo.time.date()
        if not self.hours.is_open(algo.time, False):
            return  # 提前收市日，15:30 不会有数据，信号也不会建仓
        for ticker, (report_date, when, key) in list(self.events.items()):
            if (ticker, report_date) in self.done or self.book.has_open(ticker):
                continue
            entry_date, exit_date = self.schedule_for(report_date, when)
            if entry_date != today:
                continue
            self.done.add((ticker, report_date))
            last = self.book.last_open.get(ticker)
            if last and (today - last).days < MIN_DAYS_BETWEEN_TRADES:
                self.book.skip(None, "20 天内做过")
                continue
            pred, rank = self.picks[key]
            fly = Fly(key=key, ticker=ticker, report_date=report_date, when=when,
                      entry_date=entry_date, exit_date=exit_date, pred=pred, pred_rank=rank)
            try:
                self._subscribe(fly)
            except Exception as err:
                self.book.skip(None, f"订阅失败 {type(err).__name__}")
                continue
            if fly.contracts:
                self.book.add(fly)

    def _subscribe(self, fly) -> None:
        algo = self.algo
        equity = algo.add_equity(fly.ticker, Resolution.MINUTE,
                                 data_normalization_mode=DataNormalizationMode.RAW)
        fly.equity = equity.symbol
        price = equity.price
        if price <= 0:
            self.book.skip(None, "没有股价")
            return
        chain = [c for c in algo.option_chain(equity.symbol) if c.expiry.date() > fly.exit_date]
        if not chain:
            self.book.skip(None, "没有平仓日之后到期的期权")
            return
        fly.expiry = min(c.expiry for c in chain)
        chain = [c for c in chain if c.expiry == fly.expiry]

        # 翅膀在跨式附近，只订阅股价 ± 跨式（昨收估，多留 20% + 2% 股价）
        calls = {c.strike: c for c in chain if c.right == OptionRight.CALL}
        puts = {c.strike: c for c in chain if c.right == OptionRight.PUT}
        both = sorted(set(calls) & set(puts))
        if not both:
            self.book.skip(None, "没有 call put 都有的行权价")
            return
        k0 = min(both, key=lambda k: abs(k - price))
        band = 1.2 * ((calls[k0].last_price or 0) + (puts[k0].last_price or 0)) + 0.02 * price
        for c in chain:
            if abs(c.strike - price) <= band:
                option = algo.add_option_contract(c.symbol, Resolution.MINUTE)
                option.set_option_assignment_model(NullOptionAssignmentModel())
                option.set_fill_model(MidFillModel())
                fly.contracts.append(c.symbol)

    # --- 16:05：退订用不上的合约，丢掉过期事件

    def cleanup(self) -> None:
        for fly in self.book.with_status("prepared", "signaled", "sized", "rejected", "failed", "skipped", "closed"):
            self._release(fly)
            self.book.forget(fly)
        today = self.algo.time.date()
        for ticker, ev in list(self.events.items()):
            if ev[0] < today - timedelta(days=5):
                del self.events[ticker]

    def _release(self, fly) -> None:
        algo = self.algo
        for s in fly.contracts:
            if not algo.portfolio[s].invested:
                algo.remove_option_contract(s)
        if fly.equity is not None and not algo.portfolio[fly.equity].invested and not self.book.has_open(fly.ticker):
            algo.remove_security(fly.equity)
