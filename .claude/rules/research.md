---
paths:
  - "research/**"
  - "quantlab/research/**"
---

# 研究：`research/`（notebook 和脚本）和工具 `quantlab/research/`

目录和已有的研究见 `research/README.md`；工具怎么用看 `quantlab/research/` 各模块开头的说明。

## 每个研究都这样写

- **结论放在最上面**：notebook 的第一格（脚本是 README 的第一段），一句话说成了没有，再给两三个关键数字。
  失败也写，失败的研究照样留着（例子：`03_paper_factors/li2025_intan/`）。
- Write in plain English (2026-11-26; older notebooks are still Chinese). Allen 刚接触 ML：每一步之前放一张图，再用一小段话讲它在做什么，比如模型看到了什么、
  训练怎么避免看到未来、学到了什么、为什么赢或输。
- **notebook 的输出要提交**，打开就能看到图。图存在 `plots/` 的不进 git，要给人看的图放进 notebook 或 `out/`。
- 用 `quantlab.research.experiments.study(name, params)` 登记每一次研究。参数在跑之前定好，一次一个配置。

## 读数据和量结果

- 读：`quantlab.research.read`、`quantlab.research.panel`。这里可以用 `DataPortal(store, as_of=None)` 算未来的收益，
  但**算因子、训练模型的那部分只能用当时可见的数据**（时点读取、滚动训练），否则结论作废。
- 量：`quantlab.research.grading`（尺子）。不另写一套指标；尺子缺什么就加到 `quantlab/research/` 里（带测试）。
- Fama-French 因子：`quantlab.research.ff`，只给研究和评估用，不进评级。

## 登记和数据（2026-11-22）

- **短期研究的数据集用 `short_signal.dataset(store, horizon, first, features)`**：直接读因子表的每日网格，和线上打分同一份数。
  加特征 = 在 `quantlab/factors/` 登记一个因子，再回补它的历史。**回补这种一次性的重活在本机做**（Allen 2026-11-22：服务那台机器小）：
  `ql features build --grid D --from … --to … --stage data/stage/features` 先算完（每年一个文件，不碰桶、不拿锁，中断了重跑接着算），
  再 `ql features push data/stage/features` 一次性传上去（拿流水线的锁、一个数据版本；避开美东 17:00–22:30）。几天的小范围直接 `--date`。
  `build_dataset`（原型）只留给 5–7 号 notebook 重现用。
- 月度网格 = 每日网格在月初那天的行，写每日网格时自动带上；不单独建。
- `study()` 连着线上库（默认是队员账号，能写研究登记）：每次都登记；运行目录正本是只读入口时只留在本机，直连桶时传进桶。
  **试跑用 `register=False`**，定下来再正式跑。
  退出 `with` 以后又写了图：`run.upload()`。
- **名字决定它在后台归哪个策略**：`quantlab/sweetvaluelab/products.py` 里各策略的 `studies` 前缀（`short_` 是短期信号；
  `single_factor`、`long_model`、`baseline`、`ml_lgbm_`、`lab_` 是长期评级）。新方向起名要带上前缀，对不上的在"因子库"页下面。
- 消融（`ql lab ablate`）登记成研究，名字 `lab_ablate`；它只支持按月的期限，短期信号（7 个交易日）还没有消融工具。
- 回测（`ql backtest`）跑完登记进库、传进桶，后台的回测页看得到。

## 从论文挖因子（`research/03_paper_factors/<作者年份_因子>/`）

论文 → `paper.yaml`（原文的公式、规则、作者报的结果，加上我们的每一处改动）→ 代码（正式实现 + 一套不共用计算的笨办法，
互相对答案）→ 回测（论文样本期内、样本期以后都看）→ README 写结论。
