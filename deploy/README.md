# 操作手册：云上的 quant-lab

项目 `default-allen`、区域 `us-east1`。一个镜像，四样东西用它：

| 东西 | 是什么 | 怎么触发 |
|---|---|---|
| 服务 `api-qc-lab` | `/v1`（网站拉评级）、`/console`、`/health`。只读 | 网站、浏览器 |
| Job `quantlab-daily` | 每日流水线：更新数据 → 检查 → 因子 → 评级 → 发布（`quantlab/jobs/daily.py`） | 定时：美东周一到周五 18:00–22:30 每 30 分钟 |
| Job `quantlab-watchdog` | 截止检查：下一个交易日的主模型还没发布就告警 | 定时：美东周一到周五 21:30 |
| 桶 `quantlab-data-703253475033` | 数据仓库的正本，挂在服务（只读）和 `quantlab-daily`（读写）的 `/data` | — |

数据库是 Neon 的 `qclab`。密钥在 Secret Manager：`qclab-database-url`、`qclab-api-token`、`fmp-api-key`。
首次部署见 [setup.sh](setup.sh) 和 [cutover.md](cutover.md)；上云要建的东西和花费见 [cloud-checklist.md](cloud-checklist.md)。

下面的命令默认已经设了：

```bash
export PROJECT=default-allen REGION=us-east1 BUCKET=quantlab-data-703253475033
export SERVICE_URL=https://api-qc-lab-703253475033.us-east1.run.app
set -a; . ~/Github/quant-lab/.env; set +a          # QCLAB_API_TOKEN、QCLAB_DATABASE_URL
```

## 日常

**今天发布了没有**（下一个交易日的主模型）：

```bash
curl -s -H "Authorization: Bearer $QCLAB_API_TOKEN" "$SERVICE_URL/v1/status" | python3 -m json.tool
```

**流水线每一次做了什么**：每次执行最后一行日志是 `jobs.daily.outcome`，里面有评级日、状态（`done` / `waiting` / `failed` / `busy`）、每一步的状态、用时、FMP 调用次数。

```bash
gcloud run jobs executions list --job quantlab-daily --region $REGION --limit 5
gcloud logging read 'resource.type="cloud_run_job" AND jsonPayload.message="jobs.daily.outcome"' \
  --project $PROJECT --limit 3 --format='value(jsonPayload.as_of,jsonPayload.state,jsonPayload.seconds)'
```

- `waiting`：FMP 当天的数据还没到齐（收盘后 30 分钟之前也是）。不是故障，下一次触发再试。
- `busy`：上一次还在跑。正常。
- `failed`：主模型没发布成，或者数据、因子那一步失败了。下一次触发会自己重试只做没成功的那一步；到 21:30 还没好会收到 `deadline` 告警。
- 运行记录都在 `job_runs`：`product` 是 `data`（数据更新）、`features`（算因子）、`grades`（每个模型一条）。`uv run ql grades status` 能看某一天。

**手动触发一次**（和定时触发完全一样，做完的步骤会跳过）：

```bash
gcloud run jobs execute quantlab-daily --region $REGION --wait
```

**本地跑**（对着本地的数据目录和 `.env` 里的数据库；**`.env` 指的是线上库时会真的发布**，先想清楚）：

```bash
uv run ql job daily --test          # 测试角色，不进网站的拉取列表
```

## 补跑某一天

```bash
gcloud run jobs execute quantlab-daily --region $REGION --args=-m,quantlab.jobs,daily,--as-of,2026-11-20 --wait
```

只补过去的日子：数据已经是最新的，所以"数据"一步跳过；因子和评级按那一天当时可知的数据算。几天连着补时从早到晚一天一天来。
某个模型失败过、想再试一次：加 `--force`（已经发布的照样不改，只会得到 duplicate 或 conflict）。

## 切换主模型

```bash
uv run ql admin set-primary v5 --from 2026-12-01 --note "原因"
uv run ql admin list
```

生效日期是评级日。旧主模型的记录自动在前一天结束。已经发布的日子不受影响。

## 告警

告警邮件的标题是告警策略 `quantlab-alert`；日志里搜 `QUANTLAB_ALERT` 看具体内容。同一条 6 小时内只发一次。

```bash
gcloud logging read 'jsonPayload.message=~"^QUANTLAB_ALERT"' --project $PROJECT --limit 5 --format='value(timestamp,jsonPayload.message)'
```

### deadline：到点没发布

告警里写了最近一次是什么状态。按状态找原因：
- `卡在数据更新：failed data_not_ready`：FMP 还没给当天的数据。看 FMP 的状态页；一般晚一点会到，流水线 22:30 之前会一直重试。过了 22:30 还没到，第二天手动补跑（上一节）。
- `data_check_failed`：见下一节。
- `validate_failed`、`model_error`、`internal`：看 `job_runs` 里那一条的 `error`，或执行的日志。修好之后合到 `main`（会重新部署），再手动触发一次。
- `没有主模型`：角色记录有缺口，`ql admin list` 看一下，补一条 `set-primary`。

### data_check_failed：数据检查没通过

阻断级的检查没过时，数据**没有提交**，评级也不会发布。

1. 看是哪一项：告警里有；全部结果在 `data_checks` 表（`select * from data_checks where day = '<日期>' order by ok, name`）。
2. 判断是 FMP 的问题还是我们的问题：本地拉最新的数据（`uv run ql data pull gs://$BUCKET`），`uv run ql data check` 复现；对可疑的证券直接查 FMP 的接口。FMP 当天的数据不全（覆盖率低、日历少一天）多半等一会儿重跑就好；我们的代码改坏了就修代码。
3. 数据已经提交了、事后发现是错的：回退到上一个版本。在桶上回退要在云上执行（走存储接口，并且拿着流水线的锁）：
   `gcloud run jobs execute quantlab-daily --region $REGION --args=-m,quantlab.jobs,rollback,<版本> --wait`
   版本列表：`gcloud storage cat gs://$BUCKET/CURRENT` 是当前的；本地拉下来以后 `uv run ql store versions` 列出全部。
   只是本地的数据目录：`uv run ql store rollback <版本>`。
4. 确认没问题、要放行（比如 FMP 真的少了几只证券）：这是 M1 的规则，不在这里绕过。把判断写进可疑值复核（`ql data review`）或改检查的阈值（M1 的代码），合到 `main` 后手动触发一次。

### conflict：重跑得出了和已发布不同的内容

已发布的不改（规则：每个"日期 + 模型版本"只发布一次）。查原因：数据被 FMP 更正了？代码变了？对比 `job_runs` 里两条记录的 `data_version`、`code_version`。需要更正网站上的结果，就登记一个新的模型版本号，从某一天起设成主模型。

## 回滚服务

```bash
gcloud run revisions list --service api-qc-lab --region $REGION --limit 5
gcloud run services update-traffic api-qc-lab --region $REGION --to-revisions <上一个版本>=100
```

只切流量，数据库不动（迁移只加不改，旧版本照样能读）。Job 回滚：`gcloud run jobs update quantlab-daily --region $REGION --image <上一个镜像>`。

## 密钥轮换

| 换了什么 | 要改的地方 |
|---|---|
| 接口令牌 `QCLAB_API_TOKEN` | `printf %s "$NEW" \| gcloud secrets versions add qclab-api-token --data-file=-`；服务要出一个新版本才读到新值（`gcloud run services update api-qc-lab --region $REGION --update-labels rotated=$(date +%Y%m%d)`）；**网站那边的配置同时改**；本地 `.env` |
| 数据库地址 | `gcloud secrets versions add qclab-database-url --data-file=-`（从管道喂，不打印）；服务出新版本；Job 下一次执行自动读最新版本；本地 `.env` |
| FMP 密钥 | `gcloud secrets versions add fmp-api-key --data-file=-`；网站那边也用这把，一起换；本地 `.env` |

`--data-file=-` 从标准输入读，命令行和历史里都不会留下值。

## 首次部署

见 [setup.sh](setup.sh)（逐节执行，每节有验证和撤回）和 [cutover.md](cutover.md)（13 步）。

## 在真实的桶上验证读写

```bash
gcloud run jobs execute quantlab-daily --region $REGION --args=-m,quantlab.jobs,probe,--write --wait
```

读：DuckDB 通过挂载的目录读最近一年 `prices_daily` 的两列，记用时。写：在 `_probe/` 下建一个小数据目录，验证提交、冲突、回退，不碰正式数据。用完 `gcloud storage rm -r gs://$BUCKET/_probe`。

## 构建和发布

合并到 `main` 就是部署（`dev` 不部署，不从本地部署）。触发器 `quantlab-main` 跑 [cloudbuild.yaml](cloudbuild.yaml)：构建镜像（标签是提交号）→ 更新两个 Job → 更新服务。它监听的路径记在仓库根目录的 `build-triggers.json`，改触发器时两边一起改。数据库迁移在服务和 Job 启动时自动执行。
