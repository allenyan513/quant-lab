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
- `DataPortal(store, as_of=None)`（全部可见，能看到未来）**这里不许用**。只能在 `quantlab/research/` 和
  `quantlab/engine/evaluate*` 里，用来算"之后的收益"这类评估。
- 收益用 `adjust="total"` 的价格；只比拆股前后的价格用 `"split"`。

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
