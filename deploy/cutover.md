# 接管线上：操作清单（集成 I1）

每一步 Allen 确认后执行。模型：**`v5` 主、`v4` 影子**（PRD 的 D1，2026-11-19）。
不在线上库的副本上演练，迁移直接跑在线上库上（Allen 2026-11-19）。

现状：QC 在 2026-11-18 停了，旧服务最后发布 `as_of = 2026-11-19`（`v2` 序号 39、`v1` 序号 40）。
**缺口从 2026-11-20 开始。** 旧服务版本 `api-qc-lab-00009-rh6`；旧定时 `qclab-grades`、`qclab-datasets`；
旧构建触发器 `rmgpgab-api-qc-lab-us-east1-allenyan513-qc-lab--maxgm`。

| # | 做什么 | 怎么验证 | 怎么撤回 |
|---|---|---|---|
| 1 | 暂停旧定时：`gcloud scheduler jobs pause qclab-grades --location us-east1`，`qclab-datasets` 同样 | `gcloud scheduler jobs list --location us-east1` | `gcloud scheduler jobs resume …` |
| 2 | 记下现状：服务当前版本、`ql admin list`、`/v1/feed?after=30` | 写进下面的"记录" | — |
| 3 | 按 `setup.sh` 第 1–3 节建：存储桶、三个密钥、GitHub 的两个仓库密钥 | 每节的"验证" | 每节的"撤回" |
| 4 | 传数据到桶（下面"第 4 步"） | 两边的 `CURRENT` 一样 | `gcloud storage rm -r gs://$BUCKET/**` |
| 5 | 按 `setup.sh` 第 4 节建构建触发器（`_SERVICE_MODE=next`）；**Allen 同意后把 `dev` 合到 `main`**。新版本以不接流量的方式部署；它启动时直接对线上库执行迁移 005、010、020、030（只加列、加表，旧服务照常能读） | 对 `next` 地址：`/health` 正常；`ql admin list` 旧的角色记录还在；`ql grades api-diff --old <线上> --new <next>` 没有差别；对 next 地址调 probe（下面"第 5 步"）返回 `"ok": true` | 删掉 `next` 这个版本 |
| 6 | 切流量到新版本 | 线上 `/v1/feed?after=36` 和切换前相同 | `gcloud run services update-traffic api-qc-lab --region us-east1 --to-revisions api-qc-lab-00009-rh6=100` |
| 7 | 登记模型、测试跑一天：`ql admin add-model v5 --file long_v5`、`ql admin add-model v4 --file long_v4`；GitHub → Actions → daily → Run workflow（任务 daily、日期 2026-11-19、勾 test） | `ql grades compare v4-test@2026-11-19 v2@2026-11-19`；**Allen 看对比报告，决定是否继续** | 测试角色不进网站的拉取列表 |
| 8 | 定角色、补发：`ql admin set-primary v5 --from 2026-11-20`、`ql admin add-shadow v4 --from 2026-11-20`、`ql admin end-role v1 --last-day 2026-11-19`、`ql admin end-role v3 --last-day 2026-11-19`；然后从 11-20 起一天一天补（下面"第 8 步"） | 每天 `/v1/status?as_of=<D>` 是 `published`；先补 11-20 一天，确认网站同步对了再接着补 | 已发布的不能撤回，所以先只补一天 |
| 9 | 打开定时：`gh variable set QUANTLAB_SCHEDULE --body on --repo allenyan513/quant-lab`（没有这个变量时定时什么都不做）；控制台里停用旧构建触发器；`quantlab-main` 的 `_SERVICE_MODE` 改成 `traffic` | 当晚 Actions 里 daily 运行成功，`/v1/status` 是 `published` | `gh variable set QUANTLAB_SCHEDULE --body off …` |
| 10 | 观察 5 个交易日；记每天的用时和 FMP 调用次数（Actions 的输出里有） | 每天都发布了 | — |

### 第 4 步：传数据到桶（只做一次）

本机 `~/Github/quant-lab/data` 已经清理过，只剩当前版本（约 1.3 GB，含 FMP 原始响应的存档）。
**传之前停掉本机对 `data/` 的写入**；传完以后本机不再自己更新，由云上每天更新桶，本机要做研究就 `ql data pull gs://$BUCKET`。

```bash
gcloud storage rsync -r --exclude='^CURRENT$' ~/Github/quant-lab/data gs://$BUCKET
gcloud storage cp ~/Github/quant-lab/data/CURRENT gs://$BUCKET/CURRENT
gcloud storage cat gs://$BUCKET/CURRENT; cat ~/Github/quant-lab/data/CURRENT      # 两个应该一样
```

### 第 5 步：在 next 地址上验证桶的读写

```bash
NEXT=$(gcloud run services describe api-qc-lab --region us-east1 --format='value(status.traffic.filter(tag=next).url)')
curl -sS -X POST -H "Authorization: Bearer $QCLAB_API_TOKEN" "$NEXT/tasks/probe?write=true" | python3 -m json.tool
gcloud storage rm -r gs://$BUCKET/_probe          # probe 只写 _probe/，看完删掉
```

看 `ok`、`read.seconds`（读一年两列日线的用时，超过 30 秒要换读法）、`write.mount_sees_new_current`。

### 第 8 步：补发

GitHub → Actions → daily → Run workflow，任务 daily，日期依次填 2026-11-20、11-23、11-24、11-25、11-27……到接管那天，
每次等上一次跑完。补发的那几天"数据"一步跳过，因子按那一天当时可知的数据算。某一天失败就停下，看输出、修好再接着补。

## 记录

| 步骤 | 时间（美东） | 结果 |
|---|---|---|
| | | |
