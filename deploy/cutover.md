# 接管线上：操作清单（集成 I1）

每一步 Allen 确认后执行。模型：**`v5` 主、`v4` 影子**（PRD 的 D1，2026-11-19）。
不在线上库的副本上演练，迁移直接跑在线上库上（Allen 2026-11-19）。

现状：QC 在 2026-11-18 停了，旧服务最后发布 `as_of = 2026-11-19`（主模型 `v2` 序号 39、影子 `v1` 序号 40；
影子 `v3` 那一次挂在 `running`，不会再完成）。**缺口从 2026-11-20 开始。** 旧服务版本 `api-qc-lab-00009-rh6`；
旧定时 `qclab-grades`、`qclab-datasets`；旧构建触发器 `rmgpgab-api-qc-lab-us-east1-allenyan513-qc-lab--maxgm`。

## 第 0 步：接管之前

**0.1 时间安排（建议）**：周五 11-20 收盘后本机做完最后一次更新（数据到 11-20），周末做第 1–9 步。这样只要补两天：

| 评级日 `as_of` | 用到的数据 | 什么时候发 |
|---|---|---|
| 2026-11-20（周五） | 到 11-19 收盘 | 接管当天补发 |
| 2026-11-23（周一） | 到 11-20 收盘 | 接管当天补发 |
| 2026-11-24 起 | 前一个交易日收盘 | 云上定时自动发 |

接管拖到下周的话，表里每多一个交易日就多补一天（11-24、11-25、11-27……感恩节 11-26 休市）。

**0.2 本机和云上的交接**：M1 正在本机连跑三天每日更新（11-18、11-19 已经提交，11-20 是第三天）。
第三天提交、`ql data check` 全过以后，**本机就不再写 `data/`**，第 4 步把它传到桶里，之后由云上每天更新。
传之前确认没有进程在写：`ps aux | grep "[q]l data"` 应该是空的。

**0.3 在本机对线上库跑 `ql` 命令**（第 2、5、7、8 步要用）：

```bash
export QCLAB_DATABASE_URL=...      # 线上库的连接串：从 Secret Manager 的 qclab-database-url 取，不要打印、不要写进文件
export QCLAB_API_TOKEN=...         # 同上，qclab-api-token
uv run ql admin list               # 先跑这个确认连的是线上库：应该看到 v1、v2、v3 的五条角色记录
```

`ql web` 和 `ql admin` 对非本机的库默认不迁移，所以这一步不会改线上库的表结构。

**0.4 补发时重述的日期（M1 的小修，接管前合进 dev）**：每日更新把"这次发现的重述"的可知日记成 `day`
（`quantlab/data/update.py` 调 `statements.merge_versions(existing, fresh, day)`）。按日子当天跑时 `day` 就是今天，没问题；
补发时 `day` 是过去的某一天，而重述其实是今天才发现的，记成过去会让补发的那一天看到它，是一点点未来信息。
应改成"这次更新实际运行那天的交易日"。影响只在补发的那几天、而且只在恰好被重述的几期财报上；修不修由 Allen 定，不修就在第 8 步的记录里写明。

## 操作

| # | 做什么 | 怎么验证 | 怎么撤回 | 动线上吗 |
|---|---|---|---|---|
| 1 | 暂停旧定时：`gcloud scheduler jobs pause qclab-grades --location us-east1`，`qclab-datasets` 同样 | `gcloud scheduler jobs list --location us-east1` | `gcloud scheduler jobs resume …` | 是（可撤回） |
| 2 | 记下现状：服务当前版本、`ql admin list`、`/v1/feed?after=30` 的返回存一份 | 写进下面的"记录" | — | 只读 |
| 3 | 按 `setup.sh` 第 1–3 节建：存储桶、三个密钥、GitHub 的两个仓库密钥 | 每节的"验证" | 每节的"撤回" | 新建资源 |
| 4 | 传数据到桶（下面"第 4 步"） | 两边的 `CURRENT` 一样 | `gcloud storage rm -r gs://$BUCKET/**` | 只写新桶 |
| 5 | 按 `setup.sh` 第 4 节建构建触发器（`_SERVICE_MODE=next`）；**Allen 同意后把 `dev` 合到 `main`**。新版本以不接流量的方式部署；它启动时直接对线上库执行迁移 005、010、020、030（只加列、加表，旧服务照常能读） | 对 `next` 地址：`/health` 正常；`ql admin list` 旧的五条角色记录还在；`ql grades api-diff --old <线上> --new <next>` 没有差别（只允许约定的新字段）；对 next 地址调 probe（下面"第 5 步"）返回 `"ok": true` | 删掉 `next` 这个版本；表只加了列，不用回退 | **是：改线上库的表结构（不可撤回，但旧服务照常能用）** |
| 6 | 切流量到新版本 | 线上 `/v1/feed?after=36` 和第 2 步存的那份相同 | `gcloud run services update-traffic api-qc-lab --region us-east1 --to-revisions api-qc-lab-00009-rh6=100` | 是（可撤回） |
| 7 | 登记模型、测试跑一天（下面"第 7 步"） | 两份对比报告；**Allen 看过，决定是否继续** | 测试角色不进网站的拉取列表 | 写线上库（只是测试角色） |
| 8 | 定角色、补发（下面"第 8 步"） | 每天 `/v1/status?as_of=<D>` 是 `published`；先补 11-20 一天，确认网站同步对了再接着补 | **已发布的不能撤回**，所以先只补一天 | **是：网站会拿到** |
| 9 | 打开定时：`gh variable set QUANTLAB_SCHEDULE --body on --repo allenyan513/quant-lab`（没有这个变量时定时什么都不做）；控制台里停用旧构建触发器；`quantlab-main` 的 `_SERVICE_MODE` 改成 `traffic` | 当晚 Actions 里 daily 运行成功，`/v1/status` 是 `published` | `gh variable set QUANTLAB_SCHEDULE --body off …` | 是（可撤回） |
| 10 | 观察 5 个交易日；记每天的用时和 FMP 调用次数（Actions 的输出里有）。I1 验收：网站不改代码、连续 5 个交易日按时拿到评级 | 每天都发布了 | — | — |
| 11 | 收尾（观察期过了再做）：删除旧定时 `qclab-grades`、`qclab-datasets` 和旧构建触发器；旧仓库 `qc-lab` 归档 | — | 删之前先确认第 10 步通过 | 是 |

### 第 4 步：传数据到桶（只做一次）

本机 `~/Github/quant-lab/data` 已经清理过，只剩当前版本（2026-11-20 是 1.3 GB，含 FMP 原始响应的存档）。
**先确认第 0.2 步：本机最后一次更新已经提交，没有进程在写 `data/`。**
传完以后本机不再自己更新，由云上每天更新桶，本机要做研究就 `ql data pull gs://$BUCKET`。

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

### 第 7 步：登记模型，用 11-19 测试跑一天，出对比报告

```bash
uv run ql admin add-model v5 --file long_v5
uv run ql admin add-model v4 --file long_v4
# GitHub → Actions → daily → Run workflow：任务 daily、评级日 2026-11-19、勾 test
#   （发布成 v5-test、v4-test，不进网站的拉取列表）
uv run ql grades compare v2@2026-11-19 v4-test@2026-11-19     # v4 = v2 的定义 + FMP
uv run ql grades compare v3@<v3 最后发布的日子> v5-test@2026-11-19   # v5 = v3 的定义 + FMP
#   v3 的 11-19 挂在 running 没发布成；它最后发布的日子在第 2 步存的 /v1/feed 里查（应该是 11-18）
```

报告看三样：股票池重合度、同档比例、秩相关（架构文档第 13 节第 5 条）。两个模型的数据源换了（QC → FMP），
不会完全一样；要找的是"换了数据源说得通"的差别，比如股票池里多出来的是 QC 漏掉的正常股票，而不是分类错误。

### 第 8 步：定角色，补发

```bash
uv run ql admin set-primary v5 --from 2026-11-20 --by allen    # 原来的主模型 v2 自动在 11-19 结束
uv run ql admin add-shadow  v4 --from 2026-11-20 --by allen
uv run ql admin end-role v1 --last-day 2026-11-19
uv run ql admin end-role v3 --last-day 2026-11-19
uv run ql admin list                                          # 11-20 起：v5 主、v4 影子，没有别的
```

然后 GitHub → Actions → daily → Run workflow，任务 daily，评级日按第 0.1 步的表**从早到晚一天一天填**，每次等上一次跑完：

- 每一天流水线都会先看数据有没有更新到"评级日的前一个交易日"：有就跳过（比如 11-20 用 11-19 的数据，本机已经更新过），
  没有就先更新到那一天为止（只取那一天及以前的价格和市值），再算因子、评级、发布。所以一定要按日子先后补。
- 因子按那一天当时可知的数据算（`DataPortal(as_of)`）。
- 先补第一天，在网站上看到它同步过去、显示正常，再补后面的。某一天失败就停下，看 Actions 的输出，修好再接着补。
- 补发的主模型是 `v5`、影子是 `v4`，两个都发（PRD 4.1 节写的"用 v4 补发"是 D1 改之前的说法）。

## 记录

| 步骤 | 时间（美东） | 结果 |
|---|---|---|
| | | |
