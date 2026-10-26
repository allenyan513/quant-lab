# 实验登记

每次回测（`run_backtest`）和每次因子研究（`study`）都会在这里自动写一个 JSON 文件：策略、参数、数据版本、代码版本、结果。

- **提交到 git**：和模拟盘账本一样，提交时间就是"这个版本试过"的证据。一条记录一个文件，两个分支同时加记录也不会冲突。
- **版本 vs 运行**：同一个策略类（含它的源代码）、同样的参数、成交时点、成本、股票池、区间，算同一个版本；重跑只增加"运行次数"，不增加"试过的版本数"。
- 回测报告的 **Trials** 一节用这里的记录算 Deflated Sharpe（Bailey & López de Prado 2014）：试过的版本越多、它们的夏普差得越开，"纯靠运气也能拿到的最好夏普"就越高。
- 不想登记（比如测试）：`run_backtest(..., register=False)`、`study(..., register=False)`；换位置：环境变量 `QF_REGISTRY`。

```python
from qf.runs import Registry
Registry().summary()                    # 每个家族：版本数、运行次数、最好的夏普
Registry().trials("sue_large_caps")     # 每个版本一行
```

P10–P12 在框架之前做的检验没有记录在这里；需要的话可以用 `Registry().record({...})` 手工补记（`kind="backtest"`，`results` 里给出 `sharpe`、`n`、`skew`、`kurtosis`）。
