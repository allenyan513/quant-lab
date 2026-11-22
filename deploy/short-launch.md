# 短期交易信号上线清单

背景：issue #145；产品定义 PRD 4.2 节；模型 `short_v1`（`quantlab/models/short_v1.py`，成绩见
`research/02_grades_short/7_production_model.ipynb`）。分三段：**试跑（影子）→ 开接口 → 网站显示**。每段做完在最下面的"记录"里记一行。

线上的命令都要显式指定线上的配置：`QUANTLAB_ENV_FILE=.env.prod uv run ql …`（`.env.example`）。

## 第一段：试跑（网站看不到）

| 步 | 做什么 | 谁 |
|---|---|---|
| 1 | 把代码合到 `main`，等 Cloud Run 发布新修订版本。**白天做**：定时是美东 17:00 起，新的定时会带上 `grades_short`，要等服务先换成新代码 | Allen |
| 2 | 把模型文件传到桶里：`gcloud storage cp -r data/models/short_v1 gs://quantlab-data-703253475033/models/` | Allen |
| 3 | 不用单独核对文件：服务读模型文件时会核对 sha256（`short_v1.MODEL_SHA256`），文件不在或对不上，那一天记成失败并写明原因 | — |
| 4 | 登记模型：`ql admin add-model short_v1` | Claude（Allen 说可以以后） |
| 5 | 给影子角色：`ql admin add-shadow short_v1 --from <下一个评级日>` | 同上 |
| 6 | 看 5 个交易日。每天查：`ql grades status --product grades_short` 是 published；换档比例；S 档的名单看着不离谱 | Claude |

试跑期间它是影子：失败不影响长期评级，也不发告警。因子表那一天要是新代码建的（有 18 个技术因子的列），否则这一天记成失败。

**撤回**：`ql admin end-role short_v1 --last-day <今天>`。已经发布的影子评级留在库里，没人读。

## 第二段：开接口

- `quantlab/api/app.py` 的 `short_enabled` 打开，服务多出 `/v1/short/...`（格式和 `/v1` 相同，schema 2）。
- `ql admin end-role short_v1 …` 再 `ql admin set-primary short_v1 --from <日期>`（影子转主模型）。
- `quantlab/jobs/watchdog.py` 的 `PRODUCTS_WITH_PRIMARY` 加上 `grades_short`：从此它没按时发布会告警。

## 第三段：网站

sweetvaluelab.com 那边加代码读 `/v1/short` 并显示。

## 以后：重新训练（大约每季度）

`quantlab/models/` 里加 `short_v2.py`（照着 `short_v1.py`）→ `ql study short-train short_v2` → 把打印的 sha256 填进模块 →
合代码、传文件、登记、先当影子和 `short_v1` 并排跑几天 → `set-primary`。

## 记录

| 日期 | 步 | 结果 |
|---|---|---|
| 2026-11-22 | 本机试跑 | 真实数据上 2026-11-18、11-19 两天：各 2,889 / 2,886 只全部评上，打分 1 秒，两天之间换档 26.5%，发布前检查全过 |
| 2026-11-22 | 1、2 | #159 合到 `dev`，`dev` 合到 `main`（#160）；模型文件传到桶里（1,146,657 字节，和本机一致） |
| 2026-11-22 | 4、5 | 线上库登记 `short_v1`（产品 `grades_short`），从 2026-11-24 起是影子。长期评级的角色没动（v5 主、v4 影子） |
| 2026-11-22 | 提前转主模型、回补一年（Allen 定，不等试跑 5 天） | `short_v1` 从 2025-11-24 起是主模型（原来 11-24 起的影子还没生效过，直接改的）。`ql grades backfill` 回补 2025-11-24 到 2026-11-23 共 251 个评级日，全部发布成功，序号 301–551；每天换档中位数 26%、最高 43%。**2026-11-10 以前是训练见过的日子，这段历史的成绩不算数。**`/v1/short` 仍然没开，登记表里 `needs_primary` 仍是否（没按时发布不告警） |
