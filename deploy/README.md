# 操作手册

一个服务 `api-qc-lab`（Cloud Run，项目 `default-allen`、区域 `us-east1`）做所有事：

- `/v1`：网站拉评级。
- `/tasks/daily`：每日流水线（更新数据 → 检查 → 因子 → 评级 → 发布）。GitHub Actions 在美东工作日晚上每 30 分钟调一次（`.github/workflows/daily.yml`），做完的步骤跳过。
- `/tasks/watchdog`：截止检查。每晚 02:30 UTC 调一次，没发布就让那次运行失败。

数据仓库在桶 `quantlab-data-703253475033`，挂在服务的 `/data`。数据库是 Neon 的 `qclab`。
首次部署见 [setup.sh](setup.sh) 和 [cutover.md](cutover.md)；资源和费用见 [cloud-checklist.md](cloud-checklist.md)。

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

```bash
gcloud run services update-traffic api-qc-lab --region us-east1 --to-revisions <上一个版本>=100
```

## 换令牌

`QCLAB_API_TOKEN` 换了要改四处：Secret Manager 的 `qclab-api-token`（`printf %s "$NEW" | gcloud secrets versions add qclab-api-token --data-file=-`，再让服务出一个新版本）、GitHub 仓库密钥 `QCLAB_API_TOKEN`、网站那边、本地 `.env`。

## 发布新代码

合并到 `main` 就是部署：构建触发器 `quantlab-main` 跑 [cloudbuild.yaml](cloudbuild.yaml)。不从本地部署。
