# region imports
from AlgorithmImports import *

# endregion


class Short7d(QCAlgorithm):
    """短期：未来 7 个交易日的涨幅在股票池里排第几。每个交易日开盘前用因子表和训练出来的模型打分，发出看法，不下单。

    看法（emit_insights）：打上分的每只一个 UP，magnitude = 模型的分数（越大越可能排在前面，只比大小）；
    没打上分的一个 FLAT，tag = 原因。看法有效 10 天（约 7 个交易日）。
    每日生产（config.json 里 live = true）把每天的看法发到桶里的 results/short_7d/<日期>.json（quantlab/outputs.py）。

    参数（config.json 有默认值）：
      version  模型版本，quantlab.models.get(version)；当前 short_v1（树在 <数据目录>/models/short_v1/）
      grid     D = 每个交易日（默认）；M = 只在每月第一个交易日（回测想快一点时用）
    """

    PERIOD = timedelta(days=10)

    def initialize(self):
        self.set_start_date(2020, 1, 1)
        self.set_cash(1_000_000)
        self._model = self.model(self.get_parameter("version", "short_v1"))
        self._grid = self.get_parameter("grid", "D")
        if self._grid not in ("M", "D"):
            raise ValueError(f"参数 grid 只能是 M 或 D，收到 {self._grid!r}")
        spy = self.add_equity("SPY", Resolution.DAILY).symbol
        days = self.date_rules.every_day(spy) if self._grid == "D" else self.date_rules.month_start(spy)
        self.schedule.on(days, self.time_rules.at(9, 0), self.rank)

    def rank(self):
        as_of = self.time.date()
        x = self.features(names=self._model.FEATURES, grid=self._grid)   # 行索引 Symbol；只有股票池里的
        if x.empty or x["date"].iloc[0].date() != as_of:
            self.error(f"{as_of}：因子表（grid={self._grid}）里没有这一天，今天不出看法")
            return
        symbols = {s.id.sid: s for s in x.index}
        scores, reasons = self._model.score(x.set_axis(list(symbols)))
        scores = scores.dropna()
        version = self._model.VERSION
        insights = [Insight.price(symbols[sid], self.PERIOD, InsightDirection.UP, magnitude=float(v),
                                  source_model=version) for sid, v in scores.items()]
        insights += [Insight.price(s, self.PERIOD, InsightDirection.FLAT, source_model=version,
                                   tag=reasons.get(sid) or "no_score")
                     for sid, s in symbols.items() if sid not in scores.index]
        self.emit_insights(insights)
        self.set_runtime_statistic("最近一天", str(as_of))
        self.plot("看法数量", "打上分的", len(scores))
        self.log(f"{as_of} {version}：股票池 {len(symbols)}，打上分的 {len(scores)}")
