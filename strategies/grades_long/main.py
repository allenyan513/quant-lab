# region imports
from AlgorithmImports import *
from quantlab.contracts import grades as contract  # 输出格式（和网站的约定，契约 K8）

# endregion


class GradesLong(QCAlgorithm):
    """长期评级（M3 文档 10.2 节）。每个评级日开盘前，用因子表和模型给股票池打分，分档，存下结果。不下单。

    参数：
      model  模型版本（默认 v5，主模型；Allen 2026-11-19 决定 D1），quantlab.models.get(model)
      grid   M = 每月第一个交易日（回测的默认）；D = 每天（每日生产的默认）
      role   primary / shadow / test，写进内容里；不给就不写

    和 M4 的 grade_day（因子表 → 模型 → 分档 → 内容）做的是同一件事，只是套在算法的外壳里。
    因子表是数据的一部分（M2 的 ql features build），引擎不在回测中途现算：表里没有那一天就报错并跳过。
    结果存进 object_store：每日生产 stock_grades/daily/<as_of>.json，回测 stock_grades/backtest/<as_of>.json。
    """

    def initialize(self):
        self.set_start_date(2008, 1, 1)
        self.set_cash(1_000_000)
        self._model = self.model(self.get_parameter("model", "v5"))
        self._role = self.get_parameter("role") or None
        self._grid = self.get_parameter("grid", "D" if self.live_mode else "M")
        if self._grid not in ("M", "D"):
            raise ValueError(f"参数 grid 只能是 M 或 D，收到 {self._grid!r}")
        spy = self.add_equity("SPY", Resolution.DAILY).symbol
        days = self.date_rules.every_day(spy) if self._grid == "D" else self.date_rules.month_start(spy)
        self.schedule.on(days, self.time_rules.at(9, 0), self.grade)

    def grade(self):
        as_of = self.time.date()
        x = self.features(names=self._model.FEATURES, grid=self._grid)   # 行索引 Symbol；只有股票池里的
        if x.empty or x["date"].iloc[0].date() != as_of:
            self.error(f"{as_of}：因子表（grid={self._grid}）里没有这一天，今天不评级")
            return
        scores, reasons = self._model.score(x.set_axis([s.id.sid for s in x.index]))
        tickers = {s.id.sid: s.value for s in x.index}
        graded = contract.assign(scores.rename(tickers), schema=self._model.SCHEMA)
        body = contract.payload(as_of, x["known_date"].iloc[0].date(), self._model.VERSION, self._model.UNIVERSE,
                                list(tickers.values()), graded, {tickers[k]: v for k, v in reasons.items()},
                                schema=self._model.SCHEMA, role=self._role)
        where = "daily" if self.live_mode else "backtest"
        self.object_store.save(f"stock_grades/{where}/{as_of}.json", json.dumps(body, separators=(",", ":")))
        self.set_runtime_statistic("最近评级日", str(as_of))
        self.plot("评级数量", "已评级", sum(body["counts"][g] for g in "SABCD"))
        self.log(f"{as_of} {body['model_version']}：股票池 {body['universe']['size']}，{body['counts']}")
