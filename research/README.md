# 研究记录：P0–P12、P14–P16

量化选股（美股横截面）一步一步做的过程。每个阶段一个文件夹，可单独运行；结论汇总在 [研究笔记 #85](https://github.com/allenyan513/quant-lab/issues/85)，博客图表脚本在 [blog/](blog/)。

在阶段的文件夹里运行：

```bash
cd research/p06-data
../../.venv/bin/python panel.py
```

研究阶段的代码之间可以互相引用（例如 P10 用 P6 / P8 的工具）；框架 `qf` 从不引用这里的代码，只读 `data/`。

## 学习路线：量化选股（横截面分析）

目标：理解量化选股，做出作品集项目。美股；阶段二起用 FMP 付费 API。代码由 Claude 写，Allen 读懂、review。每个项目一个子文件夹，可单独运行，完整输出在各自的 `output_*.log`。

| 阶段 | 项目 | 文件夹 | 做什么 | 核心概念 | 状态 |
|---|---|---|---|---|---|
| 一：方法论（Kaggle 年度数据） | P0 | [p00-data-eda/](p00-data-eda/) | 5 年数据探索 | 面板数据、市场状态 | ✅ |
| | P1 | [p01-time-split/](p01-time-split/) | 随机划分 vs walk-forward | 时间泄漏、按年评估 | ✅ |
| | P2 | [p02-single-factor/](p02-single-factor/) | 单因子研究：40 个因子的“因子动物园” | Rank IC、ICIR、分组收益、多空、因子聚类、行业倾斜 | ✅ |
| | P3 | [p03-sector-neutral/](p03-sector-neutral/) | 行业中性化（+ 去极值、标准化） | 因子是真的，还是只是行业 | ✅ |
| | P4 | [p04-multi-factor/](p04-multi-factor/) | 多因子合成：等权 → IC 加权 → 线性回归（树模型留到 P9） | 机器学习在选股里的角色 | ✅ |
| | P5 | [p05-backtest/](p05-backtest/) | 回测：多头、多空、换手、交易成本、小盘股、市值加权 | 纸面收益 vs 真实收益 | ✅ |
| 二：真实设定（FMP 月度数据） | P6 | [p06-data/](p06-data/) | 搭建月度数据集（带财报发布日期、含退市公司） | point-in-time、幸存者偏差 | ✅ |
| | P7 | [p07-price-factors/](p07-price-factors/) | 价格类因子（动量、反转、波动率），对照 Kenneth French 数据库 | 经典异象复现 | ✅ |
| | P8 | [p08-single-factor/](p08-single-factor/) | 月度单因子：IC（Newey-West 修正）、分组收益、换手、IC 衰减，和阶段一对照 | 阶段一的结论在真实数据上还成立吗 | ✅ |
| | P9 | [p09-multi-factor-ml/](p09-multi-factor-ml/) | 多因子 + 机器学习：等权 / IC 加权 / OLS / Ridge / Lasso / LightGBM / MLP，walk-forward + purge，最终回测 | 迷你版 Gu-Kelly-Xiu (2020) | ✅ |
| 三：新信号与作品集 | P10 | [p10-earnings-drift/](p10-earnings-drift/) | 新信号：盈余公告后漂移（EPS / 营收意外、公告期异常收益），检验是否是新信息、能否用于只做多的大公司组合 | 新信息 vs 更复杂的模型 | ✅ |
| | P11 | [p11-analyst-ratings/](p11-analyst-ratings/) | 新信号：分析师评级上调 / 下调（结果：大公司里无效） | 消息被吸收的速度、数据是否真的 point-in-time | ✅ |
| | P12 | [p12-press-releases/](p12-press-releases/) | 新信号：财报新闻稿的语气（SEC EDGAR 8-K 附件 99.1，免费），Loughran-McDonald 词典（结果：两天内被定价，无漂移；FinBERT / LLM 对照跳过） | 文本信息、法律套话、语气变化 | ✅ |
| | P13 | 仓库根目录的 `qf/`、`strategies/`、`ledger/` | 把研究做成框架：时点正确的数据层、回测、因子研究工具、模拟盘（[设计 #83](https://github.com/allenyan513/quant-lab/issues/83)） | 从研究到实盘 | 进行中 |
| | P14 | [p14-options-iv/](p14-options-iv/) | 新信号：期权隐含波动率（Interactive Brokers 只读 API 的 30 天 IV / HV）：IV 水平、IV−RV、IV 变化、IV 超额，只看 100 亿以上、只做多（结果：全部无效） | 幸存者偏差有多大、数据源自己也会错 | ✅ |
| | P15 | [p15-quality-growth-screen/](p15-quality-growth-screen/) | 散户的条件筛选能不能当策略：一个 YouTube 科普视频的 11 个 Finviz 条件（利润率、3 / 5 年增长、负债权益比、动量），写成 qf 策略回测（结果：跑输等权和市值加权基准，2022 年 −42%） | 硬门槛筛选、行业集中、已知因子暴露 | ✅ |
| | P16 | [p16-sue-history/](p16-sue-history/) | 把 SUE 的检验往回推到 2008 年（#28）。第 0 步：用标普 500 的历史成分股量出 FMP 在 2021 年以前缺了哪些大公司（结果：2007 年底缺 23%，包括 2008 年倒掉的全部大金融股；2015 年以后只缺 2–7%，几乎都是被收购的） | 幸存者偏差有多大、升级套餐解决不了缺公司 | 进行中 |
| 可选 | | | 稳健性和过拟合检验 / Qlib 基准对比 | | |

核心公式（Grinold & Kahn 主动管理基本定律）：**IR ≈ IC × √breadth**。年度数据一年只调仓一次，breadth 太小，所以阶段二要换成月度数据。

## 阶段一的数据

数据：Kaggle「200+ Financial Indicators of US Stocks (2014-2018)」，5 个年份文件。每个文件 = 当年年报的 ~220 个指标 + **下一年**的股价涨跌幅。

```bash
.venv/bin/python research/p00-data-eda/download_data.py   # 下载数据到 data/raw/（约 40 MB，不进 git）
```

NSCC 课上的 v4（`2026-10-20-finance-v4`）只用了 2018 一年的数据、随机划分训练/测试，得到 ROC-AUC 0.76。这个结果不可信，这里用 5 年数据把它做对。
