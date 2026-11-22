# 接管线上：操作清单（集成 I1）

每一步 Allen 确认后执行。模型：**`v5` 主、`v4` 影子**（PRD 的 D1，2026-11-19）。
不在线上库的副本上演练，迁移直接跑在线上库上（Allen 2026-11-19）。

现状（2026-11-21 从新服务的接口读到的，更正了原来的说法）：旧流程一直工作到 2026-11-20（周五），最后发布的是 `as_of = 2026-11-23`
（`v2` 主模型序号 45，`v1`、`v3` 影子序号 46、47，发布于 11-20 17:00 UTC）。**没有缺口，不用补发。新平台要接的第一天是 `as_of = 2026-11-24`**（周一晚上那次）。
原来写的"QC 在 11-18 停了、最后发布 11-19、缺口从 11-20 开始"不对。

**2026-11-21 改：旧服务已经删除。** Allen 在控制台把服务 `api-qc-lab` 连同全部版本删了（美东 10:21）。清单因此变简单，也少了退路：

- 没有"新旧并排、对比无误再切流量"了：新服务直接接流量。原来的第 6 步（切流量）并进第 5 步，`ql grades api-diff` 不做。
- 没有"切回旧版本"的退路。新服务有问题就修代码再合到 `main`；数据库里已发布的评级不受影响。
- **服务由 Allen 在 Cloud Run 控制台手动管理**（2026-11-21 定）：建服务、配置、每次发布新代码，都在控制台里操作。仓库里不再有 `cloudbuild.yaml` 和 `setup.sh`。要填的每一项在 [README.md](README.md) 的"服务的配置"一节。
- **`QCLAB_API_TOKEN` 一定要配**：没配令牌的服务对谁都不校验（`quantlab/api/auth.py`，给本机开发留的），而这个服务是公开访问的。
- 数据库地址和接口令牌原来从旧服务的环境变量里抄，现在要 Allen 从别处拿：数据库地址在 Neon 控制台（项目 `qclab`、分支 `main`、库 `qclab`、**角色 `qclab_writer`**，不是默认的 `qclab_owner`：表是 `qclab_writer` 建的，迁移要表的所有者）；接口令牌用网站那边配着的那个（换了的话网站也要改）。
- **服务换了名字，地址也变了**：Allen 新建的服务叫 `api-quant-lab`，地址 `https://api-quant-lab-703253475033.us-east1.run.app`。旧地址 `https://api-qc-lab-703253475033.us-east1.run.app` 从删除那一刻起返回 404。网站那边配的地址要换成新的，GitHub 的 `QCLAB_API_URL` 也填新的。

| # | 做什么 | 怎么验证 | 怎么撤回 |
|---|---|---|---|
| 1 | 暂停旧定时：`gcloud scheduler jobs pause qclab-grades --location us-east1`，`qclab-datasets` 同样 | `gcloud scheduler jobs list --location us-east1` | `gcloud scheduler jobs resume …` |
| 2 | 记下现状。服务已删，接口读不到；数据库里的发布记录等第 5 步新服务起来以后用 `/v1/feed?after=30` 和 `ql admin list` 补记 | 写进下面的"记录" | — |
| 3 | 建存储桶（已做，见记录）；GitHub 的两个仓库密钥 `QCLAB_API_URL`、`QCLAB_API_TOKEN`（README"GitHub 这边要配的"） | `gh secret list --repo allenyan513/quant-lab` | `gh secret delete <名字> --repo allenyan513/quant-lab` |
| 4 | 传数据到桶（下面"第 4 步"） | 两边的 `CURRENT` 一样 | `gcloud storage rm -r gs://$BUCKET/**` |
| 5 | **Allen 同意后把 `dev` 合到 `main`**；Allen 在控制台建服务 `api-quant-lab` 并部署 `main` 的代码，配置照 README"服务的配置"填。服务启动时对线上库执行迁移 005、010、020、030（只加列、加表） | `/health` 返回 200；不带令牌调 `/v1/status` 是 401、带令牌是 200；`/v1/feed?after=36` 能看到序号 37–40（旧的发布记录还在）；`ql admin list` 旧的角色记录还在；调 probe（下面"第 5 步"）返回 `"ok": true` | 没有旧版本可切回。有问题：修代码合到 `main` 再部署；要先停掉就在控制台删服务（数据库和桶不受影响） |
| 6 | （并进第 5 步） | — | — |
| 7 | 登记模型、测试跑一天：`ql admin add-model v5 --file long_v5`、`ql admin add-model v4 --file long_v4`；GitHub → Actions → daily → Run workflow（任务 daily、日期 2026-11-23、勾 test） | `ql grades compare v5-test@2026-11-23 v2@2026-11-23`；**Allen 看对比报告，决定是否继续** | 测试角色不进网站的拉取列表 |
| 8 | 定角色、补发：`ql admin set-primary v5 --from 2026-11-24`、`ql admin add-shadow v4 --from 2026-11-24`、`ql admin end-role v1 --last-day 2026-11-23`、`ql admin end-role v3 --last-day 2026-11-23`；没有要补发的日子（下面"第 8 步"） | 周一晚上流水线跑完后 `/v1/status?as_of=2026-11-24` 是 `published`，网站同步到了 v5 的评级 | 已发布的不能撤回。角色在 11-24 的评级发布之前可以改回去 |
| 9 | 打开定时：`gh variable set QUANTLAB_SCHEDULE --body on --repo allenyan513/quant-lab`（没有这个变量时定时什么都不做）；控制台里停用旧仓库的构建触发器（`rmgpgab-api-qc-lab-…`） | 当晚 Actions 里 daily 运行成功，`/v1/status` 是 `published` | `gh variable set QUANTLAB_SCHEDULE --body off …` |
| 10 | 观察 5 个交易日；记每天的用时和 FMP 调用次数（Actions 的输出里有） | 每天都发布了 | — |

### 第 4 步：传数据到桶（只做一次）

本机 `~/Github/quant-lab/data` 已经清理过，只剩当前版本（约 1.3 GB，含 FMP 原始响应的存档）。
**传之前停掉本机对 `data/` 的写入**；传完以后本机不再自己更新，由云上每天更新桶，本机要做研究就 `ql data pull gs://$BUCKET`。

```bash
gcloud storage rsync -r --exclude='^CURRENT$' ~/Github/quant-lab/data gs://$BUCKET
gcloud storage cp ~/Github/quant-lab/data/CURRENT gs://$BUCKET/CURRENT
gcloud storage cat gs://$BUCKET/CURRENT; cat ~/Github/quant-lab/data/CURRENT      # 两个应该一样
```

### 第 5 步：验证桶的读写

```bash
URL=https://api-quant-lab-703253475033.us-east1.run.app
curl -sS -X POST -H "Authorization: Bearer $QCLAB_API_TOKEN" "$URL/tasks/probe?write=true" | python3 -m json.tool
gcloud storage rm -r gs://$BUCKET/_probe          # probe 只写 _probe/，看完删掉
```

看 `ok`、`read.seconds`（读一年两列日线的用时，超过 30 秒要换读法）、`write.mount_sees_new_current`。

### 第 8 步：补发（2026-11-21：不需要了）

旧流程已经发布到 `as_of = 2026-11-23`，没有缺的交易日。以后要补跑某一天：GitHub → Actions → daily → Run workflow，任务 daily，填日期。
补跑的那一天"数据"一步跳过，因子按那一天当时可知的数据算。

## 记录

| 步骤 | 时间（美东） | 结果 |
|---|---|---|
| — | 2026-11-21 10:21 | Allen 在控制台删除服务 `api-qc-lab`（含版本 00001–00009；删之前接流量的是 `api-qc-lab-00009-rh6`，1 vCPU / 1 GiB）。接口此后返回 404 |
| 1 | 2026-11-21 10:24 | `qclab-grades`（`0 0-2,16-23 * * *` UTC，调 `/tasks/grades`，最后一次 11-21 02:00 UTC）、`qclab-datasets`（`0,20,40 11-15 1-9 * *` UTC，调 `/tasks/datasets`）都已暂停 |
| 2 | 2026-11-21 | 只记到旧服务的版本和定时的配置；发布记录等新服务起来后补 |
| 3（桶） | 2026-11-21 10:35 | 桶 `quantlab-data-703253475033` 建好：US-EAST1、统一权限、禁止公开、开版本、旧版本 30 天后删；默认计算账号有 `objectAdmin` |
| 4 | 2026-11-21 11:15 | 本机 `data/` 传到桶，约 1.44 GB；两边的 `CURRENT` 都是 `2026-11-20T1423Z-f7f050` |
| — | 2026-11-21 | Allen 定：服务全部在 Cloud Run 控制台手动管理。删掉 `deploy/cloudbuild.yaml`、`deploy/setup.sh`，不建触发器 `quantlab-main`，不用 Secret Manager 的那套命令 |
| 5（进行中） | 2026-11-21 11:00 | Allen 把 `dev` 合到 `main`（#149，提交 `dfb4028`），在控制台新建服务 `api-quant-lab` 并设了持续部署。镜像构建成功；新修订版本 `api-quant-lab-00003-bf4` 启动失败：`QCLAB_DATABASE_URL` 填的不是 `qclab` 项目的库（主机 `ep-small-fog-aqj1lcvq`，不属于现有任何项目），Neon 拒绝了密码。正确的是 `qclab` 项目 `main` 分支，主机 `ep-winter-waterfall-b7mk4e0o…c-13…`。卷也还没挂。流量仍在占位的 `00002` 上 |
| 5（进行中） | 2026-11-21 18:34 | 换成 `qclab` 项目的地址后连上了，修订版本 `api-quant-lab-00004-sjk` 启动仍失败：`must be owner of table job_runs`。库里的表（`job_runs`、`grades_*`、`schema_migrations`）的所有者是 `qclab_writer`（旧服务用的角色），这次填的是 `qclab_owner`，迁移 005 要改表、改不了。已执行的迁移是 1–4。要换成 `qclab_writer` 的连接串 |
| 5 | 2026-11-21 18:44 | 换成 `qclab_writer` 后启动成功（`api-quant-lab-00006-wwh`）：迁移 5、10、20、30 执行完；`/health` 200；不带令牌 401、带令牌 200；`/v1/feed?after=30` 能看到序号 31–47；模型和角色记录都在（v2 主，v1、v3 影子）。网站后端 `api-sweetvaluelab-com` 的 `QCLAB_API_URL` 改成新地址，两边的 `QCLAB_API_TOKEN` 对齐 |
| 5（probe） | 2026-11-21 18:45 | 第一次读写测试失败：卷没带装载选项，刚用存储接口写的 `CURRENT` 从挂载的目录读不到。命令行补选项也失败（`metadata-cache-negative-ttl-secs` Cloud Run 不支持） |
| 5（probe） | 2026-11-21 18:53 | Allen 在控制台的"装载选项"里把元数据缓存存留时间、统计信息缓存、类型缓存都设成 0（`api-quant-lab-00007-8dk`）。**读写测试通过**：`ok: true`、`mount_sees_new_current: true`、提交冲突和回退都对。读一年两列日线（129 万行）用时 26.4 秒，接近"超过 30 秒要换读法"的线，观察期留意 |
| 7 | 2026-11-21 19:30 | 登记 `v5`（`long_v5`）、`v4`（`long_v4`），没给角色 |
| 7（第一次跑） | 2026-11-21 18:55–19:51 | 测试角色给 `2026-11-23` 跑 `v5`、`v4`。限速 300：价格 19 分钟、市值约 18 分钟（不打日志）、财报 667 只。没跑完：Allen 把 `QUANTLAB_FMP_RATE` 改成 600，新修订版本上线时旧实例被关，这次运行中断，数据没提交 |
| 7（第二次跑） | 2026-11-21 19:52–20:31 | 限速 600（`api-quant-lab-00008-lbj`）。**39.5 分钟跑完**：数据 37.6 分钟（FMP 15,914 次、73.6 MB；价格 10.5 分钟），因子表 80 秒，两个模型打分发布 2 秒。发布 `v5-test` 序号 48、`v4-test` 序号 49；数据版本到 `2026-11-22T0131Z-01153f`。待复核 4 个：新证券 2 只、`split_pending` 1 条（10 合 1）、`price_gap` 1 只（QNCX）。**接口最后返回 500**：拿着流水线锁的连接被 Neon 的 idle-in-transaction 超时掐了，放锁时报错（修复见 PR #152，要在第一次正式运行前上线） |
| 7（对比） | 2026-11-21 20:40 | `2026-11-23` 一天：`v4-test` 对 `v2`（同一个定义）同档 63.5%、差一档以内 96.0%、名次相关 0.821；`v5-test` 对 `v3`（同一个定义）同档 68.3%、94.5%、0.852；`v5-test` 对 `v2` 58.6%、96.8%、0.834。股票池重合 92.5%（新 2,875 只评上级 2,781，旧 2,677 只评上级 2,231）。都高于预期线（85% / 50% / 0.7）。Allen 看过，决定切 |
| 8 | 2026-11-21 21:10 | `set-primary v5 --from 2026-11-24`、`add-shadow v4 --from 2026-11-24`、`end-role v1 --last-day 2026-11-23`、`end-role v3 --last-day 2026-11-23`。`v2` 的主模型角色自动到 11-23 为止。核对：`/v1/status?as_of=2026-11-23` 是 `published`（主模型 `v2`）；`as_of=2026-11-24` 是 `not_started`（主模型 `v5`）；网站默认的拉取列表（主和影子）里没有两条测试结果 |
| 9（准备） | 2026-11-21 21:07 | GitHub 仓库密钥 `QCLAB_API_URL`、`QCLAB_API_TOKEN` 配好。验证：从 Actions 手动触发 probe，HTTP 200、`ok: true`（读一年日线 30.9 秒，刚过 30 秒的线）。`QUANTLAB_SCHEDULE` 一开始被设成了**密钥**，定时读的是**变量**（`vars.`），所以定时还关着；等锁的修复（#152）上线并验证后再用 `gh variable set` 打开 |
| 9（上线） | 2026-11-21 21:27–21:33 | `dev` 合到 `main`（#154，提交 `9ba5a84`），持续部署出修订版本 `api-quant-lab-00009-8zm`，接全部流量；控制台里的变量、卷的选项、资源都沿用 |
| 9（验证） | 2026-11-21 21:35 | 新版本上重跑 `2026-11-23`（测试角色）：**HTTP 200**，68 秒，四步都是 `skipped`（数据已更新、因子表已有、两个模型已发布），没有告警，日志里没有 `db.advisory_lock.lost` |
| 9（验证） | 2026-11-21 21:40–21:47 | 在线上的 Neon 上用修复后的代码拿一把测试用的锁（键 990000001）404 秒，每分钟让另一条连接抢一次：7 次都抢不到，拿锁的连接一直活着，放掉后能拿到。**保活撑过了 5 分钟的 idle-in-transaction 超时** |
| 9（开关） | 2026-11-21 21:12 | Allen 把 `QUANTLAB_SCHEDULE` 设成了**变量** `on`。定时已打开；下一次触发是 2026-11-23（周一）美东 17:00，给 `as_of = 2026-11-24` 评级，主模型 `v5`。那个同名的密钥没有作用，可以删 |

## 回补 v5 一年的历史（2026-11-22）

Allen 定：新主模型要有一年的历史，不等每天攒。用 `ql grades backfill`（本机算，直接发布到线上库；数据版本 `2026-11-22T0131Z-01153f`）。

| 日子 | v5 的角色 | 为什么 | 结果 |
|---|---|---|---|
| 2025-11-24 到 2026-10-29（234 天） | 主模型 | 这段日子当时还没有任何模型发布过 | 全部发布，序号 50–283 |
| 2026-10-30 到 2026-11-23（17 天） | 影子 | 当时的主模型是 v1、v2，库里每天只能有一个主模型，已发布的不改 | 全部发布，序号 284–300 |
| 2026-11-24 起 | 主模型 | 接管时设的 | 周一晚上第一次定时发布 |

- 每天换档中位数 0.9%、最高 3.8%；股票池 2,870–2,913 只。
- 回补的是“按今天的数据版本重算的历史”：每天只看当时可知的数据，发布时间是 2026-11-22。
- 这 251 条进了 `/v1/feed`，网站下次同步会收到。网站按“最新一天的主模型”定显示哪个模型：11-23 仍是 v2，11-24 起是 v5。
