#!/usr/bin/env bash
# 首次创建云上资源的命令（deploy/cutover.md 第 3 步）。Allen 2026-11-19 定的简化版：
#   - 不用 Cloud Run Job、Cloud Scheduler、Cloud Monitoring 告警：每日流水线跑在现有的服务 api-qc-lab 里，
#     由 GitHub Actions 定时调（.github/workflows/daily.yml），出问题 GitHub 发邮件
#   - 不建服务账号：沿用项目默认的计算账号（旧服务、旧构建触发器现在就用它）
#   - 不建镜像仓库：沿用已有的 cloud-run-source-deploy
# 要新建的只有：一个存储桶、三个密钥、一个构建触发器（第 4 节，在控制台里建）。
#
# **一节一节复制到终端执行**，执行前看一眼，执行后跑那一节的"验证"。值都不打印。
echo "这个文件要一节一节复制执行，不要整个跑。" >&2
exit 1

# ── 0. 变量（每开一个新终端先执行这一节）──────────────────────────────────────────────
PROJECT=default-allen
REGION=us-east1
PROJECT_NUMBER=$(gcloud projects describe $PROJECT --format='value(projectNumber)')   # 应该是 703253475033
BUCKET=quantlab-data-$PROJECT_NUMBER
SA=$PROJECT_NUMBER-compute@developer.gserviceaccount.com                             # 默认的计算账号
gcloud config set project $PROJECT

# ── 1. 存储桶：数据仓库的正本（约 0.6 GB）──────────────────────────────────────────────
# 区域 us-east1、标准存储、统一的桶级权限、禁止公开；开对象版本（误删能恢复），旧版本 30 天后删
gcloud storage buckets create gs://$BUCKET --location=$REGION --default-storage-class=STANDARD \
  --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update gs://$BUCKET --versioning
printf '%s' '{"rule": [{"action": {"type": "Delete"}, "condition": {"daysSinceNoncurrentTime": 30, "isLive": false}}]}' \
  > /tmp/quantlab-lifecycle.json
gcloud storage buckets update gs://$BUCKET --lifecycle-file=/tmp/quantlab-lifecycle.json
gcloud storage buckets add-iam-policy-binding gs://$BUCKET --member=serviceAccount:$SA --role=roles/storage.objectAdmin
# 验证：gcloud storage buckets describe gs://$BUCKET --format='yaml(location,versioning,uniform_bucket_level_access)'
# 撤回：gcloud storage rm -r gs://$BUCKET（桶里有数据时会全删，先确认）

# ── 2. 三个密钥（Secret Manager）────────────────────────────────────────────────────
# qclab-database-url、qclab-api-token：**2026-11-21 改**：旧服务已删，下面 env_of_service 那两行不能用了，
# 换成 cutover.md"第 3 步"的写法（值由 Allen 从 Neon 控制台和网站的配置里拿，键盘输入）。原来的做法：
# 沿用服务 api-qc-lab 直接配的环境变量的值（管道直接喂，不打印）
# fmp-api-key：本地 .env 里的 FMP_API_KEY
gcloud services enable secretmanager.googleapis.com
env_of_service() {
  gcloud run services describe api-qc-lab --region $REGION --format=json \
    | python3 -c 'import json,sys; env={e["name"]: e.get("value", "") for e in json.load(sys.stdin)["spec"]["template"]["spec"]["containers"][0].get("env", [])}; sys.stdout.write(env[sys.argv[1]])' "$1"
}
env_of_service QCLAB_DATABASE_URL | gcloud secrets create qclab-database-url --replication-policy=user-managed --locations=$REGION --data-file=-
env_of_service QCLAB_API_TOKEN    | gcloud secrets create qclab-api-token    --replication-policy=user-managed --locations=$REGION --data-file=-
grep '^FMP_API_KEY=' ~/Github/quant-lab/.env | cut -d= -f2- | tr -d '\n"' \
                                  | gcloud secrets create fmp-api-key        --replication-policy=user-managed --locations=$REGION --data-file=-
for s in qclab-database-url qclab-api-token fmp-api-key; do
  gcloud secrets add-iam-policy-binding $s --member=serviceAccount:$SA --role=roles/secretmanager.secretAccessor
done
# 验证（只看长度）：for s in qclab-database-url qclab-api-token fmp-api-key; do echo -n "$s "; gcloud secrets versions access latest --secret=$s | wc -c; done
# 撤回：gcloud secrets delete <名字>

# ── 3. GitHub Actions 的两个仓库密钥（定时调服务用；值不打印）─────────────────────────────
gh secret set QCLAB_API_URL --repo allenyan513/quant-lab --body "https://api-qc-lab-$PROJECT_NUMBER.$REGION.run.app"
gcloud secrets versions access latest --secret=qclab-api-token | gh secret set QCLAB_API_TOKEN --repo allenyan513/quant-lab
# 验证：gh secret list --repo allenyan513/quant-lab
# 撤回：gh secret delete <名字> --repo allenyan513/quant-lab

# ── 4. 构建触发器 quantlab-main（在控制台里建：GitHub 仓库的授权要在浏览器里点）───────────────
# Cloud Build → 触发器 → 创建：
#   名字 quantlab-main；区域 global；事件"推送到分支"；仓库 allenyan513/quant-lab
#   （如果列表里没有：连接仓库，在 GitHub 上给 Cloud Build 应用加上这个仓库）；分支 ^main$；
#   配置"Cloud Build 配置文件"，位置 deploy/cloudbuild.yaml；
#   包含的文件：照 build-triggers.json 的 include 抄；忽略的文件：**/*.md；
#   替换变量 _SERVICE_MODE = traffic（2026-11-21 改：旧服务已删，next 模式的 --no-traffic 在服务不存在时不能用）；
#   服务账号：默认的计算账号（和旧触发器一样）
# 验证：gcloud builds triggers describe quantlab-main
# 撤回：gcloud builds triggers delete quantlab-main
