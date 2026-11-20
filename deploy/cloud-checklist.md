# 上云清单（M5 A 阶段，2026-11-19）

要建哪些云上资源、给什么权限、花多少钱、怎么切过去，以及哪些要 Allen 操作或决定。**这份清单里的东西都还没建**；
命令在 [setup.sh](setup.sh)、[scheduler.sh](scheduler.sh)、[alerts.sh](alerts.sh)，顺序在 [cutover.md](cutover.md)。

## 1. 要建的资源

全部在项目 `default-allen`、区域 `us-east1`。

| # | 资源 | 名字 | 规格 / 要点 | 命令在 |
|---|---|---|---|---|
| 1 | 接口 | run、cloudscheduler、secretmanager、artifactregistry、cloudbuild、storage、monitoring | 开着不花钱 | setup.sh §1 |
| 2 | 存储桶 | `quantlab-data-703253475033` | 标准存储；统一的桶级权限；禁止公开；对象版本开，旧版本 30 天后删 | setup.sh §2 |
| 3 | 服务账号 | `sa-quantlab` | 服务和两个 Job 运行时用 | setup.sh §3 |
| 4 | 服务账号 | `sa-quantlab-build` | 构建触发器用 | setup.sh §3 |
| 5 | 密钥 | `qclab-database-url`、`qclab-api-token` | 值从现在服务 `api-qc-lab` 直接配的环境变量迁过来（管道喂进去，不打印） | setup.sh §4 |
| 6 | 密钥 | `fmp-api-key` | 值从本地 `.env` 来（和网站共用的那把） | setup.sh §4 |
| 7 | 镜像仓库 | `quantlab`（Docker） | 留最近 10 个、30 天以上的删 | setup.sh §5 |
| 8 | Cloud Run Job | `quantlab-daily` | 2 vCPU / 8 GiB，超时 2 小时，不自动重试，挂桶读写到 `/data` | setup.sh §6、jobs.yaml |
| 9 | Cloud Run Job | `quantlab-watchdog` | 1 vCPU / 1 GiB，超时 10 分钟，只连数据库 | setup.sh §6、jobs.yaml |
| 10 | 构建触发器 | `quantlab-main` | 绑 `allenyan513/quant-lab` 的 `main`，跑 `deploy/cloudbuild.yaml`；**要在控制台里建**（GitHub 授权） | setup.sh §9 |
| 11 | 定时 | `quantlab-daily` | 美东周一到周五 18:00–22:30 每 30 分钟 → `quantlab-daily` | scheduler.sh §2 |
| 12 | 定时 | `quantlab-watchdog` | 美东周一到周五 21:30 → `quantlab-watchdog` | scheduler.sh §3 |
| 13 | 通知渠道 | 邮件（Allen） | 邮箱执行时填，不进 git | alerts.sh §1 |
| 14 | 告警策略 | `quantlab-alert` | 任务日志里出现 `QUANTLAB_ALERT` → 邮件；同一条 6 小时内不重复 | alerts.sh §2 |
| — | 预算告警（B 阶段，可选） | 每月 $50，50% / 90% / 100% 发邮件 | | alerts.sh §3 |

**要改的已有资源**（只在 cutover.md 第 6、7、12 步，各有撤回办法）：

- 服务 `api-qc-lab`：换镜像；账号换成 `sa-quantlab`；环境变量改成从 Secret Manager 读；加挂载桶（只读）。先以不接流量的方式部署（`--no-traffic --tag next`），对比无误再切流量。
- 旧定时 `qclab-grades`、`qclab-datasets`：暂停（观察期过后再删）。
- 旧构建触发器 `rmgpgab-api-qc-lab-…-maxgm`：停用。
- 数据库 Neon `qclab`：新版本的服务或 Job 第一次启动时执行迁移 005、010、020、030（只加列、加表，旧服务照常能读）。按 Allen 2026-11-19 的决定不在副本上演练，直接跑在线上库上；迁移后用 `ql admin list` 确认旧的角色记录还在。

**和原方案（M5 文档第 6 节）不一样的地方**：

- 截止检查是一个单独的 Job `quantlab-watchdog`，不是"触发 `quantlab-daily` 但覆盖命令"。这样定时只要 `run.invoker`，不要"带覆盖参数启动"的权限；规格也小（不挂桶、不要 FMP 密钥）。
- 定时从 18:00 开始（原方案 18:30）：早一次空跑，换来 FMP 数据到得早时更早发布。改回 18:30 只要改 scheduler.sh 的一行。
- 密钥是三个（原文"读下面四个密钥"是笔误：列出来的就是三个）。

## 2. 权限

| 谁 | 权限 | 范围 | 为什么 |
|---|---|---|---|
| `sa-quantlab` | `roles/storage.objectAdmin` | 只在桶 `quantlab-data-…` 上 | 读写数据仓库 |
| `sa-quantlab` | `roles/secretmanager.secretAccessor` | 只在三个密钥上 | 运行时读密钥 |
| `sa-quantlab` | `roles/run.invoker` | 只在两个 Job 上 | 定时以它的身份启动 Job |
| `sa-quantlab-build` | `roles/run.developer` | 项目 | 更新服务和 Job 的镜像 |
| `sa-quantlab-build` | `roles/iam.serviceAccountUser` | 只在 `sa-quantlab` 上 | 以 `sa-quantlab` 的身份部署 |
| `sa-quantlab-build` | `roles/artifactregistry.writer` | 只在仓库 `quantlab` 上 | 推镜像 |
| `sa-quantlab-build` | `roles/logging.logWriter` | 项目 | 写构建日志 |

服务 `api-qc-lab` 保持"允许未经身份验证的调用"（和现在一样：应用自己用令牌鉴权）。
B 阶段的 `launch`（从界面发起回测）要给 `sa-quantlab` 加"带覆盖参数启动 Job"的权限（`roles/run.jobsExecutorWithOverrides`，只在 `quantlab-backtest` 上），到时候再加。

## 3. 费用估计

按 GCP 公开价格（us-east1）粗算，没扣免费额度，实际以账单为准。

| 项 | 怎么算的 | 每月 |
|---|---|---|
| `quantlab-daily` | 每个交易日第一次真干活约 45 分钟 + 9 次空跑各约 1.5 分钟 ≈ 1 小时；2 vCPU × $0.000018/秒 + 8 GiB × $0.000002/秒 ≈ $0.19/小时；22 个交易日 | 约 $4–5 |
| `quantlab-watchdog` | 每天 1 分钟，1 vCPU / 1 GiB | < $0.1 |
| 服务 `api-qc-lab` | 和现在一样，空闲缩到 0 | $0–2（已经在付） |
| 存储桶 | 当前版本约 0.6 GB × $0.020/GB；每日更新重写今年的分区，留下的旧文件约 40 MB/天，清理任务（`ql data gc`，B 阶段做成定时）之前一个月涨约 1 GB | < $0.1 |
| 桶的读写次数 | 挂载读 Parquet 是很多次范围读取，每天几万到十几万次 × $0.0004/千次 | < $1 |
| 镜像仓库 | 镜像约 1.4 GB（解压后），压缩后约 0.5 GB × 最多 10 个 | 约 $0.3–0.5 |
| Cloud Build | 每次合并到 main 构建约 5 分钟，在免费额度内 | $0 |
| 定时 | 每个账号 3 个免费；过渡期新旧共 4 个 | $0–0.1 |
| Secret Manager | 3 个密钥的当前版本 × $0.06 | 约 $0.2 |
| 告警 | 一个告警条件（Cloud Monitoring 对告警条件可能收费） | $0–1.5 |
| 下载到本机 | `ql data pull` 拉增量，每天几十 MB × $0.12/GB（不拉就没有） | < $0.2 |
| **合计** | | **约 $5–10 / 月**，在 $50 的预算内（PRD 的 D4）。大头是 `quantlab-daily` 的计算 |

一次性的：本机数据目录的当前版本（约 0.6 GB；目录 26 GB 里其余是旧版本留下的文件，不传）传到桶里，上传不收费。

## 4. 切换步骤（摘要，详细的在 cutover.md）

0. （建议现在）暂停旧定时 `qclab-grades`、`qclab-datasets`。
1. 记录现状。2. Neon 开备份分支。3. 建桶、账号、密钥、镜像仓库、两个 Job。
4. 本机数据目录的当前版本（`ql job stage`，约 0.6 GB）传到桶；云上跑 `probe --write` 验证读写。
5. （取消：Allen 2026-11-19 决定不在副本上演练，直接改线上。）
6. 建构建触发器；**dev 合到 main** → 镜像、Job、不接流量的服务版本（线上库在这时迁移）；`ql admin list` 确认旧角色还在，`ql grades api-diff` 比新旧两个服务没有差别。7. 切流量。
8. 云上 `--test` 跑 11-19，出对比报告。9. **Allen 决定是否继续。**
10. `v5` 主模型、`v4` 影子，都从 11-20 起。11. 从 11-20 起一天一天补发。
12. 建告警、建两个新定时、停旧触发器、触发器改成 `traffic`。13. 观察 5 个交易日。

## 5. 要 Allen 操作的

| 什么时候 | 做什么 |
|---|---|
| 第 0 步 | 点头暂停两个旧定时（或者推到第 12 步） |
| 第 2 步 | Neon 控制台开分支 |
| 第 3 步 | 逐节执行 setup.sh（要项目 Owner 权限；会建资源、迁密钥） |
| 第 4 步 | 在自己电脑上 `ql job stage` + `gcloud storage rsync` 传数据（只做一次）；传之前停掉本机对 `data/` 的写入 |
| 第 6 步 | 控制台里建构建触发器（GitHub 授权要在浏览器里点）；**同意把 `dev` 合到 `main`**（这一下会对线上库执行迁移） |
| 第 7 步 | 同意切流量 |
| 第 9 步 | 看对比报告，决定是否继续 |
| 第 12 步 | 填告警邮箱；同意停旧定时、旧触发器 |

## 6. 要 Allen 决定的

1. ~~首次装载用哪份数据~~：**Allen 2026-11-19 定了：传本机的**（只传当前版本，约 0.6 GB）。传上去以后本机不再自己更新，改成从桶里拉。
2. **补发用哪个模型**：PRD 4.1 节写"用 `v4` 补发"，是 D1 改之前写的。按 11-19 的 D1，补发的日子 `v5` 是主模型、`v4` 是影子，两个都发。请确认。
3. **旧定时什么时候停**：现在（建议，免得每小时攒一条失败记录）还是接管那天。
4. 定时从 18:00 还是 18:30 开始（见第 1 节）。

## 7. 接管时要在真实环境里核实的（测试里只能用假的）

| # | 什么 | 怎么核实 | 不行怎么办 |
|---|---|---|---|
| 1 | 挂载选项的写法（`uid=…;gid=…;implicit-dirs;metadata-cache-ttl-secs=0;…`）Cloud Run 认不认；镜像里的 `nobody` 能不能写挂载的目录（M1 的 FMP 流量账本走挂载写） | `probe --write`；第一次真跑 `daily` | 照报错改 setup.sh §6 的 `MOUNT_OPTS`；实在不行 Job 用 root 跑 |
| 2 | 刚用存储接口写进去的新版本，挂载的目录里马上看得见 | `probe` 输出的 `mount_sees_new_current` | 流水线读 CURRENT 本来就走存储接口；数据文件和清单都是新名字，不受缓存影响 |
| 3 | DuckDB 通过挂载读一年两列 `prices_daily` 的用时 | `probe` 输出的 `read.seconds` | 超过 30 秒：DuckDB 换成直接读 `gs://`（改动限在 `Store._paths`，要和 M0 商量） |
| 4 | 流水线整个运行期间拿着一个数据库连接上的锁（连接上一直有一个没结束的事务）；Neon 会不会把它当空闲事务断掉 | 只读查询 `show idle_in_transaction_session_timeout`；第一次真跑看日志 | 断了只影响"互斥"：后面的步骤照样做完，发布有唯一索引兜底；必要时改成定期发心跳 |
| 5 | `gcloud run deploy` 一次把环境变量从"直接配"换成"读密钥"（`--set-env-vars` 配 `--set-secrets`），以及 `--clear-volumes` 配 `--add-volume` | 第 6 步的构建日志 | 先手动部署一个不接流量的版本，去掉旧的两个变量，再让触发器接着做 |
| 6 | 8 GiB 内存够不够每日更新加算一天的因子 | 第一次真跑看内存峰值 | 调到 16 GiB（setup.sh §6 一个参数） |
| 7 | 每天的用时、FMP 调用次数 | 观察期每天记 `jobs.daily.outcome` 的 `seconds`、`fmp_calls` | — |
