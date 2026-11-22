# 操作手册

一个服务 `api-quant-lab`（Cloud Run，项目 `default-allen`、区域 `us-east1`）做所有事：

- `/v1`：网站拉评级。
- `/tasks/daily`：每日流水线（更新数据 → 检查 → 因子 → 评级 → 发布）。GitHub Actions 在美东工作日晚上每 30 分钟调一次（`.github/workflows/daily.yml`），做完的步骤跳过。
- `/tasks/watchdog`：截止检查。每晚 02:30 UTC 调一次，没发布就让那次运行失败。

数据仓库在桶 `quantlab-data-703253475033`，挂在服务的 `/data`。数据库是 Neon 的 `qclab`。
接管线上的步骤见 [cutover.md](cutover.md)；短期交易信号上线的步骤见 [short-launch.md](short-launch.md)；后台（Cloudflare 上的页面和登录）见 [console.md](console.md)；资源和费用见 [cloud-checklist.md](cloud-checklist.md)。

**服务由 Allen 在 Cloud Run 控制台手动管理**（2026-11-21 定）：建服务、改配置、发布新代码都在控制台里操作，仓库里没有自动部署的配置。
下面"服务的配置"是唯一的清单：控制台里改了什么，回来改这张表，免得下次不知道线上是什么样。

## 服务的配置（在控制台里填）

**建服务时定的，之后不能随便改：**

| 项 | 值 | 为什么 |
|---|---|---|
| 服务名称 | `api-quant-lab` | 地址由它决定：`https://api-quant-lab-703253475033.us-east1.run.app`。**2026-11-21 以前的服务叫 `api-qc-lab`，地址不同**：网站那边配的地址、GitHub 的 `QCLAB_API_URL` 都要用新的 |
| 区域 | `us-east1` | 同上；桶也在这个区 |
| 身份验证 | 允许未经身份验证的调用 | 网站和 GitHub 要能调到。鉴权由应用自己的令牌做 |

**"设置"标签页：**

| 项 | 值 | 为什么 |
|---|---|---|
| CPU | 2 | 内存超过 4 GiB 至少要 2 核；算因子也用得上 |
| 内存 | 8 GiB | 每日流水线要把全部日线读进来算因子。够不够看第一次真跑 |
| 请求超时 | 3600 秒 | `/tasks/daily` 是同步的，流水线跑多久请求就挂多久；默认的 300 秒会中途掐断 |
| 执行环境 | 第二代 | 挂载存储桶要用第二代 |
| 计费 | 基于请求 | 每天真正干活约 1 小时，其余时间不花钱 |
| 实例数下限 | 0 | 没有请求时缩到零 |
| 容器端口 | 8080 | 默认值 |

**"变量和密钥"标签页（名字必须一字不差，代码只认这些名字，见 `.env.example`）：**

| 名字 | 值 | 说明 |
|---|---|---|
| `QCLAB_DATABASE_URL` | Neon 的连接串：项目 `qclab`、分支 `main`、库 `qclab`、**角色 `qclab_writer`** | 机密。没有它服务起不来。主机里有 `ep-winter-waterfall-b7mk4e0o` 和 `c-13`。**角色必须是 `qclab_writer`**：库里的表都是它建的，迁移要改表，只有表的所有者能改；用 `qclab_owner` 连得上，但启动时迁移会报 `must be owner of table job_runs` |
| `QCLAB_API_TOKEN` | 接口令牌，和网站那边配的一致 | 机密。**一定要配**：没配的服务对谁都不校验 |
| `FMP_API_KEY` | FMP 的密钥 | 机密。每日更新数据要用 |
| `QUANTLAB_DATA` | `/data` | 数据目录 = 桶挂载的位置 |
| `QUANTLAB_DATA_BUCKET` | `quantlab-data-703253475033` | 告诉服务数据在桶里，写入走存储接口 |
| `QUANTLAB_FMP_RATE` | `600` | 每分钟最多调 FMP 几次。**套餐的上限是每分钟 750 次**（Allen，2026-11-21），这把密钥和 sweetvaluelab 网站共用，所以留出余量不填满。超了 FMP 返回 429，程序会等一等再试，不会坏，只会更慢。2026-11-21 以前是 300：补一周的价格（5,169 只）用了 19 分钟 |

三个机密可以直接填值，也可以"引用密钥"（Secret Manager）。直接填的话，能看这个服务配置的人都能看到值。

**"卷"标签页（新建 Cloud Storage 存储桶卷）：**

| 项 | 值 | 为什么 |
|---|---|---|
| 存储桶 | `quantlab-data-703253475033`（整个桶） | 数据仓库的正本 |
| 装载路径 | `/data` | 和变量 `QUANTLAB_DATA` 一致 |
| 只读 | 不勾 | 每日更新要写 |
| 装载选项 → 元数据缓存存留时间 | `0` 秒 | 默认 60 秒：新写进桶的东西最多一分钟后才看得见 |
| 装载选项 → 统计信息缓存大小上限 | `0` MB | 关掉"文件在不在"的缓存，包括"记住它不存在"的那部分 |
| 装载选项 → 类型缓存大小上限 | `0` MB | 关掉"这是文件还是文件夹"的缓存 |
| 装载选项 → 启用隐式目录 | 开启（默认） | 用存储接口写进去的文件夹没有"目录"对象，不开看不见 |
| 装载选项 → 唯一 ID、GID、日志级别 | 留空 | 默认权限是所有用户可读写，镜像里的 `nobody` 写得进去 |

**三个 0 不能省。** 服务写数据走存储接口、读数据走挂载的目录，挂载这一层不知道桶里多了新文件。不关缓存的话：
提交了新的数据版本，接着读到的还是旧的，或者报"不是数据目录（没有 CURRENT）"（2026-11-21 第一次读写测试就是这样失败的）。

控制台里这些栏位对应的选项是 `metadata-cache-ttl-secs=0,stat-cache-max-size-mb=0,type-cache-max-size-mb=0,implicit-dirs=true`。
`metadata-cache-negative-ttl-secs` Cloud Run 不支持，写了会部署失败。

改了卷以后用 probe 验证桶能读能写（[cutover.md](cutover.md) 的"第 5 步"），要看到 `"ok": true` 和 `"mount_sees_new_current": true`。

## GitHub 这边要配的

定时任务（`.github/workflows/daily.yml`）要调服务，需要两个仓库密钥和一个开关：

```bash
gh secret set QCLAB_API_URL --repo allenyan513/quant-lab --body "https://api-quant-lab-703253475033.us-east1.run.app"
gh secret set QCLAB_API_TOKEN --repo allenyan513/quant-lab          # 回车后粘贴令牌，值不显示
gh variable set QUANTLAB_SCHEDULE --body on --repo allenyan513/quant-lab   # 接管完成那天才打开（cutover.md 第 9 步）
```

## 今天发布了没有

```bash
curl -s -H "Authorization: Bearer $QCLAB_API_TOKEN" "$SERVICE_URL/v1/status" | python3 -m json.tool
```

或者看 GitHub → Actions → daily：每次运行的输出里有评级日、每一步的状态、用时。

## 收到 GitHub 的失败邮件

打开那次运行看输出，第一行写了是哪种：

- **截止检查有问题**（主模型到点没发布）：输出里写了卡在哪一步。FMP 没到齐就等；别的错误看那一步的说明，修好合到 `main`，再手动跑一次。
- **data_check_failed**（数据检查没通过）：数据没有提交，评级不发布。全部检查结果在数据库的 `data_checks` 表。FMP 的问题等它恢复后重跑；我们的问题修代码。数据提交了才发现错，回退：`curl -X POST -H "Authorization: Bearer $QCLAB_API_TOKEN" "$SERVICE_URL/tasks/rollback?version=<版本>"`。
- **conflict**（重跑和已发布的不同）：已发布的不改。对比两条运行记录的 `data_version`、`code_version` 查原因；要更正就登记新的模型版本号。
- **服务没有正常返回**（HTTP 不是 200）：看 Cloud Run 的日志。

## 手动跑、补跑

GitHub → Actions → daily → Run workflow：选任务（daily / watchdog / probe），daily 可以填日期补跑某一天、勾 test 以测试角色跑。

## 切换主模型

```bash
uv run ql admin set-primary v5 --from <日期> --note "原因"
```

## 暂停定时

`gh variable set QUANTLAB_SCHEDULE --body off --repo allenyan513/quant-lab`（改回 `on` 恢复）。

## 回滚服务

控制台 → Cloud Run → `api-quant-lab` → 修订版本 → 管理流量，把流量切回上一个修订版本。

## 换令牌

`QCLAB_API_TOKEN` 换了要改四处：服务的"变量和密钥"（改完部署一个新修订版本）、GitHub 仓库密钥 `QCLAB_API_TOKEN`、网站那边、本机的 `.env`（或 `.env.prod`）。

## 发布新代码

代码合到 `main` 以后，由 Allen 在控制台发布：

- **持续部署**（一次设好）：Cloud Run → `api-quant-lab` → "设置持续部署"，连 GitHub 仓库 `allenyan513/quant-lab`、分支 `^main$`、构建类型 Dockerfile（仓库根目录的 `Dockerfile`）。
  之后每次合并到 `main`，控制台自己构建并部署一个新修订版本，配置沿用上一个修订版本的。"包含的文件"可以照仓库根目录 `build-triggers.json` 的 `include` 抄，这样只改文档和研究不会重新部署。
- **或者每次手动**：Cloud Run → `api-quant-lab` → "修改和部署新的修订版本"，选新的镜像。

不从本机部署。

**运行记录里的代码版本**：每条评级运行记着是哪版代码算的。控制台的构建不往镜像里写提交号，所以云上记的是 Cloud Run 的修订版本名
（如 `api-quant-lab-00003-abc`）。在控制台的"修订版本"里点开它，能看到用的镜像和对应的提交。
