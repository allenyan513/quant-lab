# 接管线上：操作清单（集成 I1）

每一步 Allen 确认后执行。模型：**`v5` 主、`v4` 影子**（PRD 的 D1，2026-11-19）。
不在线上库的副本上演练，迁移直接跑在线上库上（Allen 2026-11-19）。

现状：QC 在 2026-11-18 停了，旧服务最后发布 `as_of = 2026-11-19`（`v2` 序号 39、`v1` 序号 40）。
**缺口从 2026-11-20 开始。**

**2026-11-21 改：旧服务已经删除。** Allen 在控制台把服务 `api-qc-lab` 连同全部版本删了（美东 10:21）。清单因此变简单，也少了退路：

- 没有"新旧并排、对比无误再切流量"了：新服务直接接流量。原来的第 6 步（切流量）并进第 5 步，`ql grades api-diff` 不做。
- 没有"切回旧版本"的退路。新服务有问题就修代码再合到 `main`；数据库里已发布的评级不受影响。
- 触发器的 `_SERVICE_MODE` 从一开始就填 `traffic`：`next` 模式用的 `--no-traffic` 在服务不存在时不能用。
- **服务由 Allen 在控制台手动建一个空壳**（2026-11-21 定）：名字 `api-qc-lab`、区域 `us-east1`、镜像用示例容器、**允许未经身份验证的调用**、基于请求计费、实例数下限 0。其余配置（2 vCPU / 8 GiB、超时、环境变量、密钥、挂载桶）第一次部署时由 `cloudbuild.yaml` 写全。
- 新建的服务默认不允许匿名访问，网站和 GitHub Actions 会被挡在外面（403）。建空壳时选了"允许未经身份验证的调用"就不用再管；没选的话第一次部署后要放开一次（第 5 步的命令；鉴权由应用自己的令牌做，和旧服务一样）。
- **`QCLAB_API_TOKEN` 一定要配**：没配令牌的服务对谁都不校验（`quantlab/api/auth.py`，给本机开发留的），而这个服务是公开访问的。
- 数据库地址和接口令牌原来从旧服务的环境变量里抄，现在要 Allen 从别处拿：数据库地址在 Neon 控制台；接口令牌用网站那边配着的那个（换了的话网站也要改）。
- 服务的地址不变：`https://api-qc-lab-703253475033.us-east1.run.app`。在新服务部署好之前，这个地址返回 404，网站拿不到评级。

| # | 做什么 | 怎么验证 | 怎么撤回 |
|---|---|---|---|
| 1 | 暂停旧定时：`gcloud scheduler jobs pause qclab-grades --location us-east1`，`qclab-datasets` 同样 | `gcloud scheduler jobs list --location us-east1` | `gcloud scheduler jobs resume …` |
| 2 | 记下现状。服务已删，接口读不到；数据库里的发布记录等第 5 步新服务起来以后用 `/v1/feed?after=30` 和 `ql admin list` 补记 | 写进下面的"记录" | — |
| 3 | 按 `setup.sh` 第 1–3 节建：存储桶、三个密钥、GitHub 的两个仓库密钥。**密钥的值由 Allen 提供**（见上面"2026-11-21 改"和下面"第 3 步"） | 每节的"验证" | 每节的"撤回" |
| 4 | 传数据到桶（下面"第 4 步"） | 两边的 `CURRENT` 一样 | `gcloud storage rm -r gs://$BUCKET/**` |
| 5 | 按 `setup.sh` 第 4 节建构建触发器（**`_SERVICE_MODE=traffic`**）；**Allen 同意后把 `dev` 合到 `main`**。触发器新建服务并接全部流量；它启动时对线上库执行迁移 005、010、020、030（只加列、加表）。建空壳时没选公开访问的话，部署完放开一次：`gcloud run services add-iam-policy-binding api-qc-lab --region us-east1 --member=allUsers --role=roles/run.invoker` | `/health` 返回 200；不带令牌调 `/v1/status` 是 401、带令牌是 200；`/v1/feed?after=36` 能看到序号 37–40（旧的发布记录还在）；`ql admin list` 旧的角色记录还在；调 probe（下面"第 5 步"）返回 `"ok": true` | 没有旧版本可切回。有问题：修代码合到 `main`；要先停掉就 `gcloud run services delete api-qc-lab`（数据库和桶不受影响） |
| 6 | （并进第 5 步） | — | — |
| 7 | 登记模型、测试跑一天：`ql admin add-model v5 --file long_v5`、`ql admin add-model v4 --file long_v4`；GitHub → Actions → daily → Run workflow（任务 daily、日期 2026-11-19、勾 test） | `ql grades compare v4-test@2026-11-19 v2@2026-11-19`；**Allen 看对比报告，决定是否继续** | 测试角色不进网站的拉取列表 |
| 8 | 定角色、补发：`ql admin set-primary v5 --from 2026-11-20`、`ql admin add-shadow v4 --from 2026-11-20`、`ql admin end-role v1 --last-day 2026-11-19`、`ql admin end-role v3 --last-day 2026-11-19`；然后从 11-20 起一天一天补（下面"第 8 步"） | 每天 `/v1/status?as_of=<D>` 是 `published`；先补 11-20 一天，确认网站同步对了再接着补 | 已发布的不能撤回，所以先只补一天 |
| 9 | 打开定时：`gh variable set QUANTLAB_SCHEDULE --body on --repo allenyan513/quant-lab`（没有这个变量时定时什么都不做）；控制台里停用旧构建触发器；`quantlab-main` 的 `_SERVICE_MODE` 改成 `traffic` | 当晚 Actions 里 daily 运行成功，`/v1/status` 是 `published` | `gh variable set QUANTLAB_SCHEDULE --body off …` |
| 10 | 观察 5 个交易日；记每天的用时和 FMP 调用次数（Actions 的输出里有） | 每天都发布了 | — |

### 第 3 步：两个要 Allen 提供的密钥（2026-11-21 改）

`setup.sh` 第 2 节里 `env_of_service` 那两行不能用了（服务已删）。换成下面的写法，值从键盘输入，不显示、不进命令历史：

```bash
gcloud services enable secretmanager.googleapis.com
read -rs V && printf '%s' "$V" | gcloud secrets create qclab-database-url --replication-policy=user-managed --locations=$REGION --data-file=- ; unset V
read -rs V && printf '%s' "$V" | gcloud secrets create qclab-api-token    --replication-policy=user-managed --locations=$REGION --data-file=- ; unset V
```

每条命令回车后粘贴值、再回车。`fmp-api-key` 和后面的授权、GitHub 仓库密钥照 `setup.sh` 原样执行。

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
URL=https://api-qc-lab-703253475033.us-east1.run.app
curl -sS -X POST -H "Authorization: Bearer $QCLAB_API_TOKEN" "$URL/tasks/probe?write=true" | python3 -m json.tool
gcloud storage rm -r gs://$BUCKET/_probe          # probe 只写 _probe/，看完删掉
```

看 `ok`、`read.seconds`（读一年两列日线的用时，超过 30 秒要换读法）、`write.mount_sees_new_current`。

### 第 8 步：补发

GitHub → Actions → daily → Run workflow，任务 daily，日期依次填 2026-11-20、11-23、11-24、11-25、11-27……到接管那天，
每次等上一次跑完。补发的那几天"数据"一步跳过，因子按那一天当时可知的数据算。某一天失败就停下，看输出、修好再接着补。

## 记录

| 步骤 | 时间（美东） | 结果 |
|---|---|---|
| — | 2026-11-21 10:21 | Allen 在控制台删除服务 `api-qc-lab`（含版本 00001–00009；删之前接流量的是 `api-qc-lab-00009-rh6`，1 vCPU / 1 GiB）。接口此后返回 404 |
| 1 | 2026-11-21 10:24 | `qclab-grades`（`0 0-2,16-23 * * *` UTC，调 `/tasks/grades`，最后一次 11-21 02:00 UTC）、`qclab-datasets`（`0,20,40 11-15 1-9 * *` UTC，调 `/tasks/datasets`）都已暂停 |
| 2 | 2026-11-21 | 只记到旧服务的版本和定时的配置；发布记录等新服务起来后补 |
| 3（桶） | 2026-11-21 10:35 | 桶 `quantlab-data-703253475033` 建好：US-EAST1、统一权限、禁止公开、开版本、旧版本 30 天后删；默认计算账号有 `objectAdmin` |
| 4 | 2026-11-21 11:15 | 本机 `data/` 传到桶，约 1.44 GB；两边的 `CURRENT` 都是 `2026-11-20T1423Z-f7f050` |
