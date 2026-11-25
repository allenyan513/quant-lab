---
paths:
  - "quantlab/products/**"
  - "quantlab/models/**"
  - "quantlab/contracts/**"
  - "quantlab/api/v1.py"
  - "tests/grades/**"
---

# 策略、模型、评级的发布

## 策略（产品）

- 名单只在 `quantlab/products/registry.py`：`grades`（长期评级，12 个月跑赢 SPY）、`grades_short`（短期信号，7 个交易日的涨幅在全部股票里的排名）。
  **加策略只改登记表**；流水线、截止检查、换档上限、后台都读它。数据库里评级、角色、运行记录按 `product` 一列分，不用建表。
- 档位：S 10% / A 20% / B 40% / C 20% / D 10%（schema 2），股票池 `us_top3000_adv1m`。
- `quantlab/contracts/grades.py` 是和网站约定的输出格式，从旧项目原样复制，**一个字不改**。

## 模型（`quantlab/models/`，一个版本一个模块）

- 模块要有 `VERSION`（全局唯一）、`PRODUCT`、`SCHEMA`、`UNIVERSE`、`FEATURES`、`DESCRIPTION` 和 `score(x) -> (分数, 原因)`。
  `score` 是纯函数：不读数据、不看时间。x 是一个评级日的因子表（行索引 sid，只含股票池）。
- **训练出来的模型**（`short_v1`）：树在 `<数据目录>/models/<版本>/model.json.gz`，写了就不改，模块里写死 `MODEL_SHA256`；
  打分用 numpy 走树（`_trained.py`），线上不装 LightGBM。重新训练 = 新版本号加新模块：`ql study short-train short_v2`，
  模型文件会自动传到桶的 `models/`，先当影子并排跑。全历史训练的模型，训练见过的日子成绩不算数。

## 发布

- **发布出去的评级不再变**（CLAUDE.md 规则 5）：每个"日期 + 模型版本"只发布一次。重跑得到相同内容记 duplicate，不同记 conflict，都不改已发布的。要更正就用新版本号。
- 角色：`primary` / `shadow` / `test`。库里的约束：每个策略每天只有一个主模型；一个模型的角色时间段不重叠。
  命令 `ql admin add-model / set-primary / add-shadow / end-role / list`。test 运行的版本号带 `-test`，不进网站的拉取列表。
- 发布前的检查（`daily.validate`）：股票池大小、各档数量、和上一个评级日相比换档的比例（上限在登记表：长期 40%，短期 60%）。
- **网站怎么读**（sweetvaluelab）：按发布序号拉 `/v1/feed`（长期）和 `/v1/short/feed`（短期，2026-11-25 起）——每个策略挂在登记表的 `v1_prefix` 下，主模型和影子都拉，页面显示"最新一天的主模型"。
  所以发布到主模型或影子的东西网站都会收到，撤不回。
- 回补过去的日子：`ql grades backfill --from --to [--product] [--models]`，按那一天的角色、日期从早到晚发布。
  它是"按今天的数据版本重算的历史"：每天只看当时可知的数据，发布时间是现在。

## 改接口

没有单独的接口说明书了（2026-11-22）：**代码和测试就是说明**。改已有的函数签名、表的列、接口的返回、和网站约定的东西时，
在 PR 说明的"风险"里写清楚改了什么、谁会受影响。
