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
网站后端、GitHub 定时 ──> Cloud Run「api-quant-lab」  /v1（网站拉评级）、/tasks/*（每日流水线）、/api（后台的接口）
浏览器 ──> Cloudflare Worker「quant-lab-console」（lab.sweetvaluelab.com）  /console 页面；/api 转发到 Cloud Run
数据：桶 quantlab-data-703253475033（挂在服务的 /data）    数据库：Neon 项目 qclab、分支 main、库 qclab
```

- **Cloud Run 由 Allen 在控制台手动管理**（2026-11-21）：改配置、回滚都在控制台。仓库里没有部署配置，不从本机部署。
  合到 `main` 后控制台的"持续部署"自己构建新修订版本（哪些路径会触发：`build-triggers.json`，是控制台设置的抄本）。
- **Cloudflare 的 Worker** 连着仓库，`main` 上 `web/` 有改动就自己构建（构建命令 `pnpm run build:cf`，根目录 `web`）。
  手动：`pnpm --dir web deploy:cf`。镜像里没有前端，直接打开 `run.app/console` 看到"前端还没有构建"是预期的。
- **数据只有一份**（2026-11-22）：正本在桶里，本机的 `data/` 是自动对齐的只读副本（`quantlab/data/mirror.py`，配置 `QUANTLAB_DATA_ORIGIN`）。
- **只有线上一个库**（2026-11-22）：本机 `.env` 就连它，没有 dev 库。本机的命令和本机后台的写操作直接作用到线上。
- 只有 Allen 说可以才把 `dev` 合到 `main`。白天合：定时美东 17:00 开始，要等服务先换成新代码。

## Cloud Run 服务的配置（控制台里改了，回来改这张表）

| 项 | 值 |
|---|---|
| 项目 / 区域 / 服务 | `default-allen` / `us-east1` / `api-quant-lab`，地址 `https://api-quant-lab-703253475033.us-east1.run.app` |
| 身份验证 | 允许未经身份验证的调用（鉴权由应用自己做） |
| CPU / 内存 | 2 / 8 GiB |
| 请求超时 | 3600 秒（`/tasks/daily` 是同步的，默认 300 秒会中途掐断） |
| 执行环境 / 计费 / 实例下限 | 第二代（挂桶要用）/ 基于请求 / 0 |
| 卷 | 桶 `quantlab-data-703253475033` 整个挂到 `/data`，可写 |
| 卷的装载选项 | 元数据缓存 0 秒、统计信息缓存 0 MB、类型缓存 0 MB、隐式目录开。**三个 0 不能省**：服务写走存储接口、读走挂载目录，不关缓存会读到旧版本或报"没有 CURRENT"。`metadata-cache-negative-ttl-secs` Cloud Run 不支持 |

环境变量（名字一字不差，说明见 `.env.example`）：

| 名字 | 值 |
|---|---|
| `QCLAB_DATABASE_URL` | Neon 的连接串，**角色必须是 `qclab_writer`**（表的所有者；别的角色启动时迁移会报 `must be owner of table`） |
| `QCLAB_API_TOKEN` | 接口令牌，网站、GitHub、本机的 `.env.prod` 都用它。换令牌要改这四处 |
| `FMP_API_KEY` | 和 sweetvaluelab 网站共用一把 |
| `QUANTLAB_DATA` / `QUANTLAB_DATA_BUCKET` | `/data` / `quantlab-data-703253475033` |
| `QUANTLAB_FMP_RATE` | `600`（套餐上限每分钟 750，留余量） |
| `QUANTLAB_ADMIN_EMAIL` / `QUANTLAB_ADMIN_PASSWORD` | 后台登录（只有 Allen）。没配时页面登录不了，不会变成不用登录 |
| `QUANTLAB_EDGE_SECRET` | 和 Cloudflare Worker 的密钥 `EDGE_SECRET` 一样。配了：`/api`、`/console` 只认 Worker 转发来的请求，`run.app` 不再是后台的第二个入口。**先给 Worker 配上（`pnpm --dir web exec wrangler secret put EDGE_SECRET`），再配这里**，反过来后台会打不开 |

## 定时（`.github/workflows/daily.yml`）

- 美东工作日 17:00 起每 30 分钟调一次 `POST /tasks/daily?product=<全部策略>`：更新数据 → 检查 → 因子 → 每个有角色的模型评级、发布。
  做完的步骤跳过，所以多调没关系；FMP 没到齐返回 waiting，下次再试。
- 每晚 02:30 UTC 调 `/tasks/watchdog`：要求按时发布的策略（登记表里 `needs_primary`）主模型还没发布就让这次运行失败，GitHub 发邮件。
- 仓库密钥 `QCLAB_API_URL`、`QCLAB_API_TOKEN`；仓库变量 `QUANTLAB_SCHEDULE = on` 才真的调（`off` = 暂停定时）。
- 手动跑、补跑：Actions → daily → Run workflow（选任务、填日期、勾 test）。
- **回补因子表**：Actions → daily → Run workflow → 任务选 `features`，填起止年份。在服务上算、直接写进桶
  （`POST /tasks/features?from=&to=`，`quantlab/jobs/features.py`），半年一次请求，拿流水线的锁，流水线在跑就等 5 分钟再试。
  本机之后打开数据会自动对齐。别在美东 17:00–22:30 的定时窗口里跑。
- 一次流水线约 40 分钟，大头是数据：价格和市值都是每只证券调一次 FMP（约 5,000 只）。

## 出了事

| 现象 | 怎么办 |
|---|---|
| 截止检查失败（主模型到点没发布） | 看那次 Actions 的输出卡在哪一步。FMP 没到齐就等；别的修好合到 `main` 再手动跑 |
| `data_check_failed` | 数据没有提交，评级不发布。结果在库里的 `data_checks` 表。数据提交了才发现错：`POST /tasks/rollback?version=<版本>` |
| `conflict`（重跑和已发布的不同） | 已发布的不改。比两条运行记录的 `data_version`、`code_version`；要更正就登记新的模型版本号 |
| 服务没有正常返回 | 看 Cloud Run 的日志 |
| 要撤掉一次发布的代码 | 控制台 → 修订版本 → 管理流量，切回上一个 |

- 运行记录里的 `code_version`：云上记的是 Cloud Run 的修订版本名（控制台的构建不往镜像里写提交号）。
- 拿着流水线锁的连接每 60 秒发一次 `select 1`（Neon 会掐掉空闲 5 分钟的事务）。
- 读写测试：Actions 里选 probe，要看到 `"ok": true` 和 `"mount_sees_new_current": true`。

- 后台的接口令牌只能读：写操作（换主模型、改复核结论）只认页面登录。登录输错按来源计数（5 次锁 15 分钟）。

## 还没做的

- 后台发起任务（新建回测、重跑、补跑）：`quantlab/jobs/launch.py` 还没有，按钮是灰的。现在补跑在 GitHub Actions 里手动跑，
  回测在本机 `ql backtest`（跑完登记进库、传进桶，后台看得到）。要做的话：接口去触发 GitHub 的 workflow_dispatch，或者用 Cloud Run Job。
- 短期信号对外：`quantlab/api/app.py` 的 `short_enabled` 打开（`/v1/short`），登记表里 `needs_primary` 改成 True，网站那边显示。
