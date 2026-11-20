# 接管线上：操作清单（集成 I1）

| | |
|---|---|
| 依据 | [M5-cloud-ops.md](../docs/milestones/M5-cloud-ops.md) 第 8 节；[ARCHITECTURE.md](../docs/ARCHITECTURE.md) 第 13 节；[M0-findings.md](../docs/milestones/M0-findings.md) 第 7 条 |
| 谁来做 | 总设计师主持，**每一步 Allen 确认后执行**。所有 `gcloud` 和写线上库的命令都由 Allen（或 Allen 当场同意后）执行 |
| 前提 | M1、M2、M4、M5 的 A 阶段都合进了 `dev`；`uv run pytest` 在 `dev` 上全过（含 `tests/m5_jobs/test_m5_integration.py`） |
| 模型 | **`v5` 主模型、`v4` 影子**（PRD 的 D1，2026-11-19 改）。M5 文档第 8 节还写着 v4 主，以 D1 为准 |

每一步有"做什么、怎么验证、怎么撤回"。做完一步在"记录"里写下时间和结果。

## 现状（2026-11-18 核查，M0-findings 第 7 条；第 1 步重新核一遍）

- 旧服务 `api-qc-lab`：版本 `api-qc-lab-00009-rh6`，100% 流量；四个环境变量直接配（`QC_USER_ID`、`QC_API_TOKEN`、`QCLAB_DATABASE_URL`、`QCLAB_API_TOKEN`）；默认计算账号。
- 数据库 Neon `qclab`：迁移 001–004；发布序号到 39；主模型 `v2`（2026-11-03 起），影子 `v1`、`v3`。
- QC 在 2026-11-18 停了。最后发布 `as_of = 2026-11-19`（`v2` 序号 39、`v1` 序号 40；`v3` 那次挂在 `running`，不用管）。**缺口从 2026-11-20 开始**：11-20、11-23、11-24、11-25、11-27……
- 旧定时 `qclab-grades`（每小时，QC 停了以后每次失败、留一条失败记录）、`qclab-datasets`；旧构建触发器 `rmgpgab-api-qc-lab-us-east1-allenyan513-qc-lab--maxgm`。

## 步骤

| # | 做什么 | 怎么验证 | 怎么撤回 |
|---|---|---|---|
| 0 | **（建议现在就做，要 Allen 点头）** 暂停旧定时 `qclab-grades`、`qclab-datasets`：QC 停了以后它们每小时失败一次，攒失败记录 | `deploy/scheduler.sh` 第 1 节的验证 | `gcloud scheduler jobs resume …` |
| 1 | 记录现状：最后发布的日期和序号、角色记录、服务当前的版本号、旧定时和旧触发器的状态（下面"第 1 步的命令"） | 填进本文的"记录" | — |
| 2 | 备份点：给 Neon 库开一个分支 `before-quantlab-cutover` | Neon 控制台里分支存在 | —（分支留到观察期结束后再删） |
| 3 | 按 `deploy/setup.sh` 第 1–7 节建：接口、桶、两个服务账号、三个密钥、镜像仓库、两个 Job（占位镜像）、构建账号的权限。**不建定时、不碰服务** | 每节的"验证" | 每节的"撤回" |
| 4 | 首次装载数据：把本机的数据目录传到桶里（下面"第 4 步"），然后在云上跑 `probe` | `probe --write` 的输出 `"ok": true`；读一年两列的用时记下来（超过 30 秒就换方案，见 M5 文档 6.1） | `gcloud storage rm -r gs://$BUCKET/**`（清空桶） |
| 5 | 演练（全在本机，对线上只读）：线上库 `pg_dump` 到本机临时的 Postgres → 跑迁移 → 登记 `v5`、`v4` → `ql job daily --as-of 2026-11-19 --test` → `ql grades compare` 对比 | 迁移通过；`v5-test`、`v4-test` 各发布一天；对比报告出来；M4 的验收清单 | 删掉本机的临时库 |
| 6 | 按 `deploy/setup.sh` 第 9 节在控制台建构建触发器 `quantlab-main`（`_SERVICE_MODE=next`）；**Allen 同意后把 `dev` 合到 `main`**。触发器构建镜像、更新两个 Job，并以**不接流量**的方式部署服务（`--no-traffic --tag next`）。**注意：新版本启动时会对线上库执行迁移 005、010、020、030…**（只加不改，第 5 步演练过，旧服务照常能读） | 构建成功；对 `next` 的地址调 `/health`；`ql grades api-diff --old <线上地址> --new <next 地址>` 逐个相同 | 删掉 `next` 这个版本：`gcloud run services update-traffic api-qc-lab --remove-tags next`，再删版本。迁移只加列和表，不需要撤回 |
| 7 | 切流量到新版本；此后旧定时调 `/tasks/grades` 会得到 404，没有副作用 | 线上地址 `/v1/feed?after=36` 返回值和切换前相同；网站那边同步正常 | `gcloud run services update-traffic api-qc-lab --region us-east1 --to-revisions api-qc-lab-00009-rh6=100` |
| 8 | 登记 `v5`、`v4`；在云上跑一次测试：`gcloud run jobs execute quantlab-daily --region us-east1 --args=-m,quantlab.jobs,daily,--as-of,2026-11-19,--test --wait`，得到 `v5-test`、`v4-test` 的 11-19 | `ql grades compare v4-test@2026-11-19 v2@2026-11-19`；`v5-test` 和 `v3` 最近一次已发布的那天比（11-19 的 `v3` 没跑完） | 测试角色不进网站的拉取列表，不用撤回 |
| 9 | **Allen 看对比报告，决定是否继续** | — | — |
| 10 | `ql admin set-primary v5 --from 2026-11-20`；`ql admin add-shadow v4 --from 2026-11-20`；`ql admin end-role v1 --last-day 2026-11-19`；`ql admin end-role v3 --last-day 2026-11-19`（`v2` 的主模型记录由 `set-primary` 在 11-19 结束） | `/v1/models` | 角色是带日期的记录：加一条把 `v2` 设回主模型的记录 |
| 11 | 补发漏掉的日期（下面"第 11 步"），从 11-20 起一天一天、按日期顺序 | 每一天 `/v1/feed` 里按序号出现；`/v1/status?as_of=<D>` 是 `published` | 已发布的不能撤回（规则如此），所以第 5 步先在本机演练过 |
| 12 | 按 `deploy/alerts.sh` 建告警；按 `deploy/scheduler.sh` **先停旧定时（如果第 0 步没做），再建两个新定时**；在控制台停用旧构建触发器；把 `quantlab-main` 的 `_SERVICE_MODE` 改成 `traffic` | 当晚自动发布成功；故意在 21:30 之前手动跑一次 `quantlab-watchdog`，Allen 收到告警邮件 | 暂停新定时；恢复旧定时 |
| 13 | 观察 5 个交易日；每天记用时、FMP 调用次数（日志里 `jobs.daily.outcome` 那一行的 `seconds`、`fmp_calls`） | 每天 `/v1/status` 是 `published` | — |

### 第 1 步的命令（都是只读的）

```bash
gcloud run services describe api-qc-lab --region us-east1 --project default-allen --format='value(status.traffic)'
gcloud scheduler jobs list --location us-east1 --project default-allen --format='table(name,state,schedule,lastAttemptTime)'
gcloud builds triggers list --project default-allen --format='table(name,disabled,github.name)'
uv run ql admin list                      # 本机，QCLAB_DATABASE_URL 指线上库（只读）
curl -s -H "Authorization: Bearer $QCLAB_API_TOKEN" "$SERVICE_URL/v1/feed?after=30" | python3 -m json.tool
```

### 第 4 步：首次装载数据

本机的数据目录（`~/Github/quant-lab/data`，约 26 GB，M1 已经装好并每天更新）就是数据仓库的正本，直接传上去，不在云上重新从 FMP 装一遍。**传之前停掉本机对 `data/` 的一切写入**（`ql data update`、`ql data load`、`ql features build`），传完以后本机不再自己更新，改成从桶里拉（`ql data pull gs://$BUCKET`）。

```bash
# 先传除 CURRENT 以外的一切（中断了重跑即可：同名就是同内容），最后才传 CURRENT
gcloud storage rsync -r --exclude='^CURRENT$' ~/Github/quant-lab/data gs://$BUCKET
gcloud storage cp ~/Github/quant-lab/data/CURRENT gs://$BUCKET/CURRENT
gcloud storage cat gs://$BUCKET/CURRENT; cat ~/Github/quant-lab/data/CURRENT      # 两个应该一样

# 在云上验证读和写（不碰正式数据：写只在 _probe/ 下）
gcloud run jobs execute quantlab-daily --region us-east1 --args=-m,quantlab.jobs,probe,--write --wait
# 看这次执行的日志里 jobs.probe 那一行：ok、read.seconds、write.mount_sees_new_current
gcloud storage rm -r gs://$BUCKET/_probe
```

传 26 GB 要多久取决于家里的上行带宽（100 Mbps 约 40 分钟）。上传不收流量费。

### 第 5 步：本机演练

```bash
pg_dump "$QCLAB_DATABASE_URL" --no-owner --no-privileges > /tmp/qclab.sql      # 对线上只读
createdb qclab_rehearsal && psql -q qclab_rehearsal < /tmp/qclab.sql
export QCLAB_DATABASE_URL=postgresql:///qclab_rehearsal                         # 之后的命令都对着本机的副本
uv run python -c "from quantlab.core import db, settings; print(db.migrate(settings.load().db_url()))"
uv run ql admin add-model v5 --file long_v5 && uv run ql admin add-model v4 --file long_v4
uv run ql job daily --as-of 2026-11-19 --test
uv run ql grades compare v4-test@2026-11-19 v2@2026-11-19
# 再演练一遍第 10、11 步（set-primary、补发 11-20 起的几天），确认 /v1/feed 的序号接着 40 往下走
```

### 第 11 步：补发漏掉的日期

```bash
for D in 2026-11-20 2026-11-23 2026-11-24 2026-11-25 2026-11-27 …; do         # 到接管那天为止的每个交易日
  gcloud run jobs execute quantlab-daily --region us-east1 --args=-m,quantlab.jobs,daily,--as-of,$D --wait || break
done
```

- 补发某一天 D 时，数据已经更新到最新，所以"数据"一步跳过；"因子"一步算 D 这一天的因子表，用的是 D−1 收盘时可见的数据（`DataPortal` 保证）。和"假如那天按时跑"一样，除了一点：**首次装载的财报都是版本 1**，那段时间里如果有公司事后改过财报，补发用的是改过的数。这个偏差接受。
- 按日期顺序补：`validate` 里"和同一模型上一个评级日比，换档不超过 40%"才有意义。
- 主模型的生效日期 `--from` 设在第一个要补的日期（11-20），否则那些天 `plan` 是空的。
- 网站那边：补发的日期在 `/v1/feed` 里按序号排在最新的位置（序号递增，`as_of` 是过去的日期）。旧系统的手动补跑也是这样，网站按序号拉、按 `as_of` 存。第 5 步在本机确认一次。
- 某一天失败（退出码 1）就停下，看日志、修好再从那一天接着补。

## 记录

| 步骤 | 时间（美东） | 谁 | 结果 |
|---|---|---|---|
| | | | |
