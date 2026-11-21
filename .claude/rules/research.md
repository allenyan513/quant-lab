---
paths:
  - "research/**"
  - "quantlab/research/**"
---

# 研究：`research/`（notebook 和脚本）和工具 `quantlab/research/`

目录和已有的研究见 `research/README.md`；工具的设计见 `docs/milestones/M2-factors-research.md`。

## 每个研究都这样写

- **结论放在最上面**：notebook 的第一格（脚本是 README 的第一段），一句话说成了没有，再给两三个关键数字。
  失败也写，失败的研究照样留着（例子：`03_paper_factors/li2025_intan/`）。
- 文字用中文、用白话。Allen 刚接触 ML：每一步之前放一张图，再用一小段话讲它在做什么，比如模型看到了什么、
  训练怎么避免看到未来、学到了什么、为什么赢或输。
- **notebook 的输出要提交**，打开就能看到图。图存在 `plots/` 的不进 git，要给人看的图放进 notebook 或 `out/`。
- 用 `quantlab.research.experiments.study(name, params)` 登记每一次研究。参数在跑之前定好，一次一个配置。

## 读数据和量结果

- 读：`quantlab.research.read`、`quantlab.research.panel`。这里可以用 `DataPortal(store, as_of=None)` 算未来的收益，
  但**算因子、训练模型的那部分只能用当时可见的数据**（时点读取、滚动训练），否则结论作废。
- 量：`quantlab.research.grading`（尺子）。不另写一套指标；尺子缺什么就加到 `quantlab/research/` 里（带测试）。
- Fama-French 因子：`quantlab.research.ff`，只给研究和评估用，不进评级。

## 从论文挖因子（`research/03_paper_factors/<作者年份_因子>/`）

论文 → `paper.yaml`（原文的公式、规则、作者报的结果，加上我们的每一处改动）→ 代码（正式实现 + 一套不共用计算的笨办法，
互相对答案）→ 回测（论文样本期内、样本期以后都看）→ README 写结论。
