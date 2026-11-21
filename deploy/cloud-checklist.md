# 上云清单（2026-11-19，简化版）

Allen 2026-11-19 定的：**只用 Cloud Run 服务，不用 Cloud Run Job、Cloud Scheduler、Cloud Monitoring 告警**。
每日流水线跑在服务 `api-quant-lab` 里（2026-11-21 以前叫 `api-qc-lab`），GitHub Actions 定时调它；出问题 GitHub 发邮件。

## 要新建的

| 东西 | 名字 | 怎么建 |
|---|---|---|
| 存储桶 | `quantlab-data-703253475033`（约 1.4 GB 数据） | 已建（2026-11-21，cutover.md 的记录） |
| 服务 | `api-quant-lab`（旧服务叫 `api-qc-lab`，已删；地址随名字变了） | **Allen 在 Cloud Run 控制台手动建、手动配、手动发布**（2026-11-21 定）。要填的每一项见 README.md"服务的配置" |
| GitHub 仓库密钥（2 个）和变量（1 个） | `QCLAB_API_URL`、`QCLAB_API_TOKEN`；`QUANTLAB_SCHEDULE` | README.md"GitHub 这边要配的"、cutover.md 第 9 步 |

2026-11-21 以前的方案是"构建触发器 `quantlab-main` + `cloudbuild.yaml` 写全服务的配置 + Secret Manager 的三个密钥"，已经不用，两个文件删了。

## 其他

| 东西 | 状态 |
|---|---|
| 默认计算账号 | 已有读写这个桶的权限。服务引用 Secret Manager 的密钥的话，还要给它读密钥的权限（控制台会提示） |
| 旧定时 `qclab-grades`、`qclab-datasets` | 已暂停 |
| 旧仓库的构建触发器 | 接管完成后停用 |
| 数据库 Neon `qclab` | 新服务第一次启动时执行迁移（只加列、加表） |

## 费用（每月）

| 项 | 估计 |
|---|---|
| 服务：每天真正干活约 1 小时（2 vCPU / 8 GiB），其余时间缩到 0 | $4–5 |
| 存储桶 | < $0.1 |
| 密钥（如果用 Secret Manager） | 约 $0.2 |
| 镜像（每次合并多一个，约 0.5 GB） | < $0.5 |
| GitHub Actions：每天等服务跑完约 55 分钟，每月约 1,200 分钟（私有仓库免费额度 2,000） | $0 |
| **合计** | **约 $5–6** |

## 要在真实环境里核实的

1. 控制台里能不能填挂载选项；镜像里的 `nobody` 能不能写挂载的目录。→ 第 5 步的 probe。
2. DuckDB 通过挂载读的速度。→ probe 的 `read.seconds`。
3. 一次流水线能不能在 60 分钟的请求超时内跑完。跑不完也不会坏：下一次调用接着做没做完的那步。→ 观察期看用时。
4. 8 GiB 内存够不够。→ 第一次真跑看内存。
5. GitHub 的定时晚多少。→ 观察期看 Actions 的运行时间。
