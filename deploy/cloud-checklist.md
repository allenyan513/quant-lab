# 上云清单（2026-11-19，简化版）

Allen 2026-11-19 定的：**只用 Cloud Run 服务，不用 Cloud Run Job、Cloud Scheduler、Cloud Monitoring 告警**。
每日流水线跑在现有的服务 `api-qc-lab` 里，GitHub Actions 定时调它；出问题 GitHub 发邮件。

## 要新建的

| 东西 | 名字 | 命令在 |
|---|---|---|
| 存储桶 | `quantlab-data-703253475033`（约 0.6 GB 数据） | setup.sh §1 |
| 密钥（3 个） | `qclab-database-url`、`qclab-api-token`、`fmp-api-key` | setup.sh §2 |
| GitHub 仓库密钥（2 个）和变量（1 个） | `QCLAB_API_URL`、`QCLAB_API_TOKEN`；`QUANTLAB_SCHEDULE` | setup.sh §3、cutover.md 第 9 步 |
| 构建触发器 | `quantlab-main`（控制台里建） | setup.sh §4 |

## 沿用、只改配置的

| 东西 | 改什么 |
|---|---|
| 服务 `api-qc-lab` | 换成新代码；2 vCPU / 8 GiB；请求超时 60 分钟；挂上桶；三个环境变量改成从密钥读。先不接流量部署，对比没问题再切 |
| 默认计算账号 | 加两个权限：读写这个桶、读这三个密钥 |
| 镜像仓库 `cloud-run-source-deploy` | 不改，新镜像放进去 |
| 旧定时 `qclab-grades`、`qclab-datasets` | 暂停 |
| 旧构建触发器 | 停用 |
| 数据库 Neon `qclab` | 新服务第一次启动时执行迁移（只加列、加表） |

## 费用（每月）

| 项 | 估计 |
|---|---|
| 服务：每天真正干活约 1 小时（2 vCPU / 8 GiB），其余时间缩到 0 | $4–5 |
| 存储桶 | < $0.1 |
| 密钥 | 约 $0.2 |
| 镜像（每次合并多一个，约 0.5 GB） | < $0.5 |
| GitHub Actions：每天等服务跑完约 55 分钟，每月约 1,200 分钟（私有仓库免费额度 2,000） | $0 |
| **合计** | **约 $5–6** |

## 要在真实环境里核实的

1. 挂载选项的写法 Cloud Run 认不认；镜像里的 `nobody` 能不能写挂载的目录。→ 第 5 步的 probe。
2. DuckDB 通过挂载读的速度。→ probe 的 `read.seconds`。
3. 一次流水线能不能在 60 分钟的请求超时内跑完。跑不完也不会坏：下一次调用接着做没做完的那步。→ 观察期看用时。
4. 8 GiB 内存够不够。→ 第一次真跑看内存。
5. GitHub 的定时晚多少。→ 观察期看 Actions 的运行时间。
