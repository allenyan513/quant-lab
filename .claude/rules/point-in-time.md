---
paths:
  - "quantlab/factors/**"
  - "quantlab/models/**"
  - "quantlab/engine/**"
  - "strategies/**"
---

# 因子、模型、算法：只看得到"当时"的数据

接口看代码：`quantlab/data/portal.py`（时点读取）、`quantlab/factors/api.py`（因子表）、`quantlab/models/`（模型）、`quantlab/engine/`（引擎）。

## 读数据只通过 `DataPortal`

- 不用 `Store.read`，不自己打开 Parquet 文件。`DataPortal` 只返回 `known_date <= visible_through` 的行。
- `as_of` 是 `date` 时，当天的数据看不到（当天 00:00）；是 `datetime` 时，16:00（美东）之前当天的数据看不到。
- 引擎每天用 `portal.at(as_of)` 换时刻，共用缓存，不要每天重新构造。
- `DataPortal(store, as_of=None)`（全部可见，能看到未来）**这里不许用**。只能在 `quantlab/research/`、
  `quantlab/engine/evaluate*` 和评级的成绩（`quantlab/sweetvaluelab/scores.py`）里，用来算"之后的收益"这类评估。
- 收益用 `adjust="total"` 的价格；只比拆股前后的价格用 `"split"`。

## 自己的数据（`data/mine/`，`quantlab/data/mine.py`）

- 队员自己的表放在 `data/mine/<名字>.parquet`，程序不同步、不清理。也只通过 DataPortal 读：`portal.mine(name)`、算法里 `self.mine(name)`。
- 约定：`date` 必须有；`known_date` 可选（没有就当 `date` 当天收盘后才知道）；`sid` 按证券的数据要有。读的时候按 `known_date`（或 `date`）`<= visible_through` 过滤。
- 帮队员写数据时把 `known_date` 想清楚（新闻发布的时刻、财报公布的日子），写错了回测就偷看未来。

## 交易（`quantlab/engine/brokerage.py`）

- 成交规则只有一套，回测和以后的纸面交易共用：t 时刻下的单在 t 之后的第一个开盘按原始开盘价成交，加滑点和手续费；
  开盘先处理当天的拆股和分红，收盘按收盘价记净值；持仓连续 5 个交易日没有价格当作退市清掉。改规则就是改这一个文件，带测试。
- 券商模拟用 `engine.market_portal(day)`（当天收盘时刻的 portal）取开盘价和公司行为，**只给券商用，不给算法**。
- 四步框架（`framework.py`）每天收盘跑一遍：组合只在有效的看法变了时重新出目标，风控每天看；单子照样下一个开盘成交。
- 不下单的算法（只出看法的）不写交易的产物（`equity.csv`、`trades.csv`、交易统计），也不碰多余的数据。

## 每天的看法和结果（`quantlab/engine/results.py`、`quantlab/outputs.py`）

- 算法发出的看法（`emit_insights` 或四步框架的 Alpha）引擎每天记一个文件：运行目录 `insights/<日期>.json`。
  `ql backtest --evaluate` 把看多的 `magnitude` 当分数上尺子。
- 平台对外的出口只有一个：`strategies/<ID>/config.json` 里 `"live": true` 的策略，每日流水线每天跑一次 live，
  把那一天的看法包一层写到桶里的 `results/<ID>/<日期>.json`（写了不改）和 `results/<ID>/index.json`。
  外面（sweetvaluelab）用只读令牌从 `/files/results/…` 读，分档、发布这些业务是读的人自己的事。
- 排名类的策略：打上分的发 `UP`、`magnitude` 放分数（越大越看好）；没打上分的发 `FLAT`、`tag` 写原因。
- **换上线策略的版本**（比如 v5 → v6），顺序不能反：
  1. 新版本用到的因子先回补进每日网格（`ql features build --grid D …`）；
  2. `ql results history <ID> --version v6 --from <切换日前一年> --to <切换日前一天>`（要能写桶：`.env.prod`），
     写进 `results/<ID>/history/v6/`。读的人看到 version 变了就去读它，个股页的走势才连得上；
  3. 改 `strategies/<ID>/config.json` 的 `version`，合进 `main`；切换比预想的晚了，同样的命令把 `--to` 改到切换前一天再跑一次。
- 漏了某一天的结果：`ql results produce <ID> --date <日期>`（已经有了就跳过）。
- 改结果文件的格式（`outputs.FORMAT`）是改对外的接口：PR 的"风险"里写清楚，并通知读的人。

## 写一个因子（`quantlab/factors/`）

```python
@factor("name", quarters=8, bars=0, source="论文或旧研究的编号", note="和旧定义的差别")
def name(x: Inputs) -> pd.Series:      # 行索引 sid，越大越好，算不出为空
    ...                                 # 只做算术：数据由框架按时点规则取好放在 x.q、x.close 里
```

- 名字就是 `features` 表的列名，重复登记会报错。
- 用财报的因子过一遍 `fresh(x, s)`：最近一期财报的期末超过 200 天就算未知。没有 `late_filing`，看不到的那期自然用上一期。

## 测试

- 用 `tests/conftest.py` 的夹具（`store`、`portal`…）。`quantlab/testing/cases.py` 里有特意安排的情况（晚报财报、改代码、退市…），
  先看有没有现成的，没有、而且测试真用得到才加。
- 时点相关的改动至少测一条："在 X 公布之前，`as_of` 早一天，结果里没有 X"。
