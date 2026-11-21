# research/

研究用的 notebook。文字用中文，结论格放在最上面。读数据用 `quantlab.research.read`、`quantlab.research.panel`，
量结果用 `quantlab.research.grading`（尺子），每次研究用 `quantlab.research.experiments.study` 登记。

| 目录 | 内容 |
|---|---|
| `00_data/` | 数据本身：`1_features_eda` 用 fg-data-profiling 给因子表做 EDA（报告在 `reports/`，不进 git） |
| `01_grades_long/` | 长期评级（12 个月）：`1_baseline` 随机基准、`2_single_factor` 单因子、`3_v5_robustness` v5 的稳健性、`4_roic_check` ROIC 比 QC 时期弱的原因、`5_ml_baseline` 让 LightGBM 学 8 个因子的权重（滚动训练，和 v5 比）、`6_ml_3m_lambdarank` 换成 3 个月和 LambdaRank、`7_ml_classification` 分类目标（直接学会不会跑赢 SPY）、`8_lab_check` 消融工具的验收和第一次真用 |
| `cols/` | 消融工具（`ql lab ablate --add-file`）用的原型列和市场序列，例子 `spy_trend.py` |
| `02_grades_short/` | 短期评级（1 个月、3 个月）。选 h 的规则在 `quantlab/research/short.py`。`1_earnings_event`：财报公告后的事件研究（工具 `quantlab/research/events.py`），没过线：消息两天内就被股价吃完。`2_rating_change_event`：分析师上调、下调评级后的事件研究，同样没过线。`3_price_signals`：五个价格信号（动量、新高、反转、低波动）在 1 个月、3 个月的尺子上，都没过线，短期评级没有候选 |
| `03_paper_factors/` | 从新论文里挖因子：一篇一个目录（`paper.yaml` 抄公式、代码、对答案、回测、结论）。`li2025_intan`：失败 |

`01_grades_long` 的两个 notebook 要在集成 I2（全历史的真实数据、月度因子表建好）时跑，结论填进最上面的格子，
并和 QC 时期的结论并排比较。旧 notebook 不搬，只作参考（`legends/`）。
