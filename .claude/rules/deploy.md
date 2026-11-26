---
paths:
  - "Dockerfile"
  - ".dockerignore"
  - "build-triggers.json"
  - ".github/**"
  - "web/wrangler.jsonc"
  - "web/worker/**"
  - "quantlab/jobs/**"
  - "quantlab/api/app.py"
  - "quantlab/core/settings.py"
  - ".env.example"
---

# 线上：怎么部署、配了什么、出了事怎么办

```
网站后端、GitHub 定时 ──> Cloud Run「api-quant-lab」  /v1、/v1/short（网站拉长期、短期评级）、/tasks/*（每日流水线）、/api（后台的接口）、
                                                     /files（只读的数据入口：队员的机器从这里下载正本，quantlab/api/files.py）
浏览器 ──> Cloudflare Worker「quant-lab-console」（lab.sweetvaluelab.com）  /console 页面；/api 转发到 Cloud Run
       ──> Neon Auth（和 sweetvaluelab 共用的账号，谷歌登录）  拿 JWT，带着它调 /api（quantlab/api/identity.py）
数据：桶 quantlab-data-703253475033（正本，不挂载）    数据库：Neon 项目 qclab、分支 main、库 qclab
```

- **Cloud Run 由 Allen 在控制台手动管理**（2026-11-21）：改配置、回滚都在控制台。仓库里没有部署配置，不从本机部署。
  合到 `main` 后控制台的"持续部署"自己构建新修订版本（哪些路径会触发：`build-triggers.json`，是控制台设置的抄本）。
- **Cloudflare 的 Worker** 连着仓库，`main` 上 `web/` 有改动就自己构建（构建命令 `pnpm run build:cf`，根目录 `web`）。
  手动：`pnpm --dir web deploy:cf`。镜像里没有前端，直接打开 `run.app/console` 看到"前端还没有构建"是预期的。
  Worker 对 `/api` 的处理（`web/worker/index.ts`）：没带 `Authorization: Bearer` 的在边缘回 401；
  名单 `EDGE_CACHE` 里的 GET（某天的评级、对比、一只股票、因子库）按"地址 + 令牌的哈希"在边缘存 5 分钟，
  响应头 `x-edge-cache: HIT|MISS`。往名单里加接口前先确认它只在流水线跑完才变。
- **数据只有一份**：正本在桶里。服务和本机一样，`QUANTLAB_DATA` 是本地盘上的目录，当正本的缓存（`quantlab/data/mirror.py`）：
  读到哪个文件才从桶里下载；写要拿着流水线的锁，提交时先把新文件推进桶、再换桶里的 CURRENT。桶不挂载。
- **只有一个库，两个账号**（2026-11-26）：`qclab_writer`（所有表的所有者，Cloud Run 和 Allen 的 `.env.prod`）、
  `qclab_member`（队员，写在 `.env.dev` 里：能读所有表、成员名单除外，只能往 `experiments` 里加和改；
  以后新建的表自动能读，要队员写的表在迁移里单独授权）。镜像里没有任何 `.env*`（`.dockerignore` 是白名单），
  所以 Cloud Run 上没配的变量不会从 `.env.dev` 补上，库必须在控制台配。
- 只有 Allen 说可以才把 `dev` 合到 `main`。白天合：定时美东 17:00 开始，要等服务先换成新代码。

## Cloud Run 服务的配置（控制台里改了，回来改这张表）

| 项 | 值 |
|---|---|
| 项目 / 区域 / 服务 | `default-allen` / `us-east1` / `api-quant-lab`，地址 `https://api-quant-lab-703253475033.us-east1.run.app` |
| 身份验证 | 允许未经身份验证的调用（鉴权由应用自己做） |
| CPU / 内存 | 2 / 8 GiB |
| 请求超时 | 3600 秒（`/tasks/daily` 是同步的，默认 300 秒会中途掐断） |
| 执行环境 / 计费 / 实例下限 | 第二代 / 基于请求 / 0 |
| 卷 | 不挂。数据目录在实例的本地盘（占内存）上，用到的文件才下载：流水线一天约 1 GB |

环境变量（名字一字不差，说明见 `.env.example`）：

| 名字 | 值 |
|---|---|
| `QCLAB_DATABASE_URL` | Neon 的连接串，**角色必须是 `qclab_writer`**（表的所有者；别的角色启动时迁移会报 `must be owner of table`） |
| `QCLAB_API_TOKEN` | 唯一的令牌：网站（`/v1`）、GitHub 定时（`/tasks`）、后台（`/api`，页面第一次打开时填，存在浏览器里）都用它。换令牌要改 Cloud Run、GitHub 密钥、网站、本机 `.env.prod`，再在后台重新填一次 |
| `QCLAB_NEON_AUTH_URL` | 后台登录用的 Neon Auth（和 sweetvaluelab 共用的账号，在 Neon 项目 quant-trading 的 production 分支）：`https://ep-wandering-water-aqttp7tz.neonauth.c-8.us-east-1.aws.neon.tech/neondb/auth`。不配 = 后台只认主令牌 |
| `QCLAB_INVITE_CODE` | 邀请码：第一次进后台要填。换了不影响已经加入的人；不配 = 谁都加入不了 |
| `QCLAB_ADMIN_EMAILS` | 加入时就是 admin 的邮箱，逗号分隔（Allen 的）。别人是 member：都能看，不能做后台的写操作 |
| `QCLAB_READ_TOKEN` | 只读令牌：只能调 `/files`（下载数据），发给队员。不配 = `/files` 只认 `QCLAB_API_TOKEN`。换了要重新发给队员 |
| `FMP_API_KEY` | 和 sweetvaluelab 网站共用一把 |
| `QUANTLAB_DATA` / `QUANTLAB_DATA_ORIGIN` | `/tmp/quantlab-data` / `gs://quantlab-data-703253475033` |
| `QUANTLAB_FMP_RATE` | `600`（套餐上限每分钟 750，留余量） |

## 定时（`.github/workflows/daily.yml`）

- 美东工作日 17:00 起每 30 分钟调一次 `POST /tasks/daily?product=<全部策略>`：更新数据 → 检查 → 因子 → 每个策略的当前版本评级、发布 → 算刚揭晓的版本成绩。
  做完的步骤跳过，所以多调没关系；FMP 没到齐返回 waiting，下次再试。
- 每晚 02:30 UTC 调 `/tasks/watchdog`：要求按时发布的策略（登记表里 `needs_primary`）当前版本还没发布就让这次运行失败，GitHub 发邮件。
- 仓库密钥 `QCLAB_API_URL`、`QCLAB_API_TOKEN`；仓库变量 `QUANTLAB_SCHEDULE = on` 才真的调（`off` = 暂停定时）。
- 手动跑、补跑：Actions → daily → Run workflow（选任务、填日期、勾 test）。
- 一次流水线约 40 分钟，大头是数据：价格和市值都是每只证券调一次 FMP（约 5,000 只）。

## 出了事

| 现象 | 怎么办 |
|---|---|
| 截止检查失败（当前版本到点没发布） | 看那次 Actions 的输出卡在哪一步。FMP 没到齐就等；别的修好合到 `main` 再手动跑 |
| `data_check_failed` | 数据没有提交，评级不发布。后台总览顶上的"数据卡住了"卡片（命令行 `ql data blocked`）写着卡在哪一项、哪只证券、怎么放行、哪几天要手动补跑和顺序；对不上的拆股在 数据 → 复核 里判。结果在库里的 `data_checks` 表。数据提交了才发现错：`POST /tasks/rollback?version=<版本>` |
| `conflict`（重跑和已发布的不同） | 已发布的不改。比两条运行记录的 `data_version`、`code_version`；要更正就发布新的版本号 |
| 服务没有正常返回 | 看 Cloud Run 的日志 |
| 要撤掉一次发布的代码 | 控制台 → 修订版本 → 管理流量，切回上一个 |

- 运行记录里的 `code_version`：云上记的是 Cloud Run 的修订版本名（控制台的构建不往镜像里写提交号）。
- 拿着流水线锁的连接每 60 秒发一次 `select 1`（Neon 会掐掉空闲 5 分钟的事务）。

## 还没做的

- 后台不发起任务：重跑、补跑在 GitHub Actions 里手动跑，回测在本机 `ql backtest`
  （跑完登记进库、传进桶，后台看得到）。真要在后台点按钮时再做：接口去触发 GitHub 的 workflow_dispatch。
- 网站显示短期信号：`/v1/short` 已经对外（2026-11-25），网站那边还要接（同步、页面）。
