# research/

研究用的 notebook。文字用中文，结论格放在最上面。读数据用 `quantlab.research.read`、`quantlab.research.panel`，
量结果用 `quantlab.research.grading`（尺子），每次研究用 `quantlab.research.experiments.study` 登记。

| 目录 | 内容 |
|---|---|
| `01_grades_long/` | 长期评级（12 个月）：`1_baseline` 随机基准、`2_single_factor` 单因子 |
| `02_grades_short/` | 短期评级（1 个月、3 个月）。选 h 的规则在 `quantlab/research/short.py` |
| `03_paper_factors/` | 从新论文里挖因子：一篇一个目录（`paper.yaml` 抄公式、代码、对答案、回测、结论）。`li2025_intan`：失败 |

`01_grades_long` 的两个 notebook 要在集成 I2（全历史的真实数据、月度因子表建好）时跑，结论填进最上面的格子，
并和 QC 时期的结论并排比较。旧 notebook 不搬，只作参考（`legends/`）。
