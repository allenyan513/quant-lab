---
paths:
  - "quantlab/sweetvaluelab/**"
  - "quantlab/models/**"
  - "tests/sweetvaluelab/**"
---

# 评级：版本和发布（`quantlab/sweetvaluelab/`，要交给 quant-trading）

这一整个目录是 sweetvaluelab.com 的业务，交接前照常运行，交接完删掉（Allen 2026-11-26）。平台只在接线点碰它
（`tests/test_boundary.py` 的 `WIRING`）。平台对外的出口是每天的结果（`quantlab/outputs.py`），
从结果文件分档和这里发布的评级逐只一样（`tests/sweetvaluelab/test_from_results.py`）。

## 策略（产品）

- 名单只在 `quantlab/sweetvaluelab/products.py`：`grades`（长期评级，12 个月跑赢 SPY）、`grades_short`（短期信号，7 个交易日的涨幅在全部股票里的排名）。
  **加策略只改登记表**；流水线、截止检查、换档上限、后台都读它。数据库里评级、发布记录、运行记录按 `product` 一列分，不用建表。
- 档位：S 10% / A 20% / B 40% / C 20% / D 10%（schema 2），股票池 `us_top3000_adv1m`。
- `quantlab/sweetvaluelab/contracts/grades.py` 是和网站约定的输出格式，从旧项目原样复制，**一个字不改**。

## 版本（代码在 `quantlab/models/`，一个版本一个模块）

- 模块要有 `VERSION`（全局唯一）、`PRODUCT`、`SCHEMA`、`UNIVERSE`、`FEATURES`、`DESCRIPTION` 和 `score(x) -> (分数, 原因)`。
  `score` 是纯函数：不读数据、不看时间。x 是一个评级日的因子表（行索引 sid，只含股票池）。
- **训练出来的模型**（`short_v1`）：树在 `<数据目录>/models/<版本>/model.json.gz`，写了就不改，模块里写死 `MODEL_SHA256`；
  打分用 numpy 走树（`_trained.py`），线上不装 LightGBM。重新训练 = 新版本号加新模块：`ql study short-train short_v2`，
  模型文件会自动传到桶的 `models/`，再 `ql versions release short_v2 --from …` 发布（会先补一年历史）。全历史训练的模型，训练见过的日子成绩不算数。

## 版本和发布（Allen 2026-11-25：像 git，一个策略一串版本，同一天只有一个当前版本）

- **没有"模型、主模型、影子、停用"这几个概念了**：版本 = 策略 + 版本号；当前版本 = 那一天在用的；别的都是历史版本。
- **发布 = 换当前版本**：`ql versions release v6 --from <评级日>`。没登记的从模型文件自动登记；
  先补这个版本 `--from` 之前一年的历史（`--history-from` 改起点，`--no-history` 不补），补的历史有失败或冲突就不换；
  再从 `--from` 起换成它，原来的当前版本在前一天结束。换回历史版本也是发布一次。`ql versions list` 看全部版本和发布记录。
  **后台不能发布**（Allen 2026-11-25）：版本在后台只是个标签（策略页顶上"长期评级 · 12 个月 · v5"），换版本只用这个命令。
  **交接完成之前，平台每天的结果也要一起换**：`ql results history` 补历史、改 `strategies/<ID>/config.json` 的 `version`
  （步骤在 `.claude/rules/point-in-time.md`），两边的版本要一致。
- 发布记录存在 `grades_role_assignments`（`role = primary` 的就是）；库里的约束：每个策略每天只有一个当前版本。
  `role = shadow` 的是 2026-11-25 以前的影子，只是历史（sql/036 把还开着的结束了），代码不再写。
- 每日流水线每个策略只跑当前版本。`ql grades run --models X --test` 可以试跑任何已登记的版本（版本号带 `-test`，不进网站的拉取列表）。
- **发布出去的评级不再变**（CLAUDE.md 规则 5）：每个"日期 + 版本"只发布一次。重跑得到相同内容记 duplicate，不同记 conflict，都不改已发布的。要更正就用新版本号。
- 发布前的检查（`daily.validate`）：股票池大小、各档数量、和上一个评级日相比换档的比例（上限在登记表：长期 40%，短期 60%）。

## 版本的成绩（`quantlab/sweetvaluelab/scores.py`，表 `version_scores`）

- 发布出去的评级等答案揭晓以后和真实的涨跌对一遍：每个版本、每个评级日、每个期限一行（Rank IC、各档的平均收益和跑赢 SPY 的比例）。
  期限在登记表的 `score_horizons`（交易日，第一个是正式的：长期 252，短期 7；长期另有 21、63 当早期参考），主指标是 `main_metric`。
- 每日流水线发布完最后一步（`scores`）把刚揭晓的算好；算不了只记日志，不影响评级。一次补齐：`ql versions score`。
- `live` = 评级日当天或之前就发布了（真考试）；false = 事后补的历史。`in_sample` = 训练见过的日子（模型模块的 `TRAINED_THROUGH`），不算数。
  训练出来的新版本要在模块里写 `TRAINED_THROUGH`，不然它见过答案的日子会混进成绩。
- 后台的"成绩"分页（`/s/<策略>/scores`）默认看当前版本，右上角可以选历史版本；口径（t 值、怎么分段）只在 `live.summary`，接口和前端不另算。

## 网站怎么读（sweetvaluelab，接口和约定都没变）

- 按发布序号拉 `/v1/feed`（长期）和 `/v1/short/feed`（短期，2026-11-25 起），每个策略挂在登记表的 `v1_prefix` 下。
  拉的是 `role=primary,shadow`，所以发布出去的网站都会收到，撤不回。
- 接口上的 `role`：`primary` = 那天的当前版本；`shadow` = 补的历史（`job.HISTORY_ROLE`），网站存下来但不显示。
  网站认"最新一天 role=primary 的那条"的版本为当前版本，所以新版本的第一条 primary 到了，网站就切过去。
- 网站个股页画的是**当前版本**一年的每日评级，所以换版本前要补历史，不然走势会从换版本那天重新开始。
- 回补过去的日子：`ql grades backfill --from --to [--product]`，按那一天的当前版本、日期从早到晚发布。
  它是"按今天的数据版本重算的历史"：每天只看当时可知的数据，发布时间是现在。

## 改接口

没有单独的接口说明书了（2026-11-22）：**代码和测试就是说明**。改已有的函数签名、表的列、接口的返回、和网站约定的东西时，
在 PR 说明的"风险"里写清楚改了什么、谁会受影响。
