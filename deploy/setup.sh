#!/usr/bin/env bash
# 首次创建云上资源的命令（docs/milestones/M5-cloud-ops.md 第 6 节；deploy/cutover.md 第 3 步）。
#
# **不是一键脚本。** 每一节复制到终端里逐条执行，执行前看一眼，执行后跑那一节的"验证"。
# 每一节都写了怎么撤回。全部由 Allen（项目 Owner）在自己的电脑上用 gcloud 执行。
#
# 约定：
# - 绝不把密钥打印到终端：从现有服务或 .env 取值时用管道直接喂给 gcloud secrets，中间不落地、不 echo。
# - 旧的 qclab-grades、qclab-datasets 定时任务和旧的构建触发器，这个文件一概不碰（停旧的在 cutover.md 第 12 步）。
echo "这个文件要一节一节复制执行，不要整个跑。见文件开头的说明。" >&2
exit 1

# ───────────────────────────────────────────────────────────────────────────────
# 0. 变量（每开一个新终端先执行这一节）
# ───────────────────────────────────────────────────────────────────────────────
PROJECT=default-allen
REGION=us-east1
PROJECT_NUMBER=$(gcloud projects describe $PROJECT --format='value(projectNumber)')   # 应该是 703253475033
BUCKET=quantlab-data-$PROJECT_NUMBER
SA=sa-quantlab@$PROJECT.iam.gserviceaccount.com
BUILD_SA=sa-quantlab-build@$PROJECT.iam.gserviceaccount.com
REPO=$REGION-docker.pkg.dev/$PROJECT/quantlab
PLACEHOLDER=us-docker.pkg.dev/cloudrun/container/job:latest     # 建 Job 时先用的公开占位镜像，第一次构建后换掉
gcloud config set project $PROJECT

# ───────────────────────────────────────────────────────────────────────────────
# 1. 打开要用的接口（已经开了的不会重复收费）
# ───────────────────────────────────────────────────────────────────────────────
gcloud services enable run.googleapis.com cloudscheduler.googleapis.com secretmanager.googleapis.com \
  artifactregistry.googleapis.com cloudbuild.googleapis.com storage.googleapis.com monitoring.googleapis.com
# 验证：gcloud services list --enabled | grep -E 'run|scheduler|secret|artifact|cloudbuild|storage|monitoring'
# 撤回：不需要（开着接口本身不花钱）

# ───────────────────────────────────────────────────────────────────────────────
# 2. 存储桶：数据仓库的正本
#    区域 us-east1、标准存储、统一的桶级权限、禁止公开访问、开对象版本（误删能恢复），旧版本 30 天后删
# ───────────────────────────────────────────────────────────────────────────────
gcloud storage buckets create gs://$BUCKET --location=$REGION --default-storage-class=STANDARD \
  --uniform-bucket-level-access --public-access-prevention
gcloud storage buckets update gs://$BUCKET --versioning
cat > /tmp/quantlab-lifecycle.json <<'EOF'
{"rule": [{"action": {"type": "Delete"}, "condition": {"daysSinceNoncurrentTime": 30, "isLive": false}}]}
EOF
gcloud storage buckets update gs://$BUCKET --lifecycle-file=/tmp/quantlab-lifecycle.json
# 验证：gcloud storage buckets describe gs://$BUCKET --format='yaml(location,versioning,lifecycle_config,uniform_bucket_level_access)'
# 撤回：gcloud storage rm -r gs://$BUCKET（桶里有数据时会全删，先确认）

# ───────────────────────────────────────────────────────────────────────────────
# 3. 服务账号
#    sa-quantlab：服务和任务运行时用。桶的对象管理员；读三个密钥；能启动两个 Job（给定时用）
#    sa-quantlab-build：构建触发器用。推镜像、更新服务和 Job、以 sa-quantlab 的身份部署
# ───────────────────────────────────────────────────────────────────────────────
gcloud iam service-accounts create sa-quantlab --display-name="quant-lab 服务和任务"
gcloud iam service-accounts create sa-quantlab-build --display-name="quant-lab 构建触发器"
gcloud storage buckets add-iam-policy-binding gs://$BUCKET --member=serviceAccount:$SA --role=roles/storage.objectAdmin
# 验证：gcloud iam service-accounts list --filter='email~quantlab'
# 撤回：gcloud iam service-accounts delete $SA；gcloud iam service-accounts delete $BUILD_SA

# ───────────────────────────────────────────────────────────────────────────────
# 4. 密钥（Secret Manager）。值都不打印：
#    qclab-database-url、qclab-api-token：沿用线上服务 api-qc-lab 现在直接配的环境变量的值
#    fmp-api-key：本地 .env 里的 FMP_API_KEY（和网站共用的那把）
# ───────────────────────────────────────────────────────────────────────────────
env_of_service() {   # 从现有服务的配置里取一个环境变量的值，输出到管道（不加换行）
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
# 验证（只看长度，不看内容）：
#   for s in qclab-database-url qclab-api-token fmp-api-key; do echo -n "$s "; gcloud secrets versions access latest --secret=$s | wc -c; done
# 撤回：gcloud secrets delete <名字>

# ───────────────────────────────────────────────────────────────────────────────
# 5. 镜像仓库（Artifact Registry）。只留最近 10 个镜像
# ───────────────────────────────────────────────────────────────────────────────
gcloud artifacts repositories create quantlab --repository-format=docker --location=$REGION \
  --description="quant-lab 的镜像"
cat > /tmp/quantlab-ar-cleanup.json <<'EOF'
[{"name": "keep-10", "action": {"type": "Keep"}, "mostRecentVersions": {"keepCount": 10}},
 {"name": "delete-old", "action": {"type": "Delete"}, "condition": {"olderThan": "30d"}}]
EOF
gcloud artifacts repositories set-cleanup-policies quantlab --location=$REGION --policy=/tmp/quantlab-ar-cleanup.json
gcloud artifacts repositories add-iam-policy-binding quantlab --location=$REGION \
  --member=serviceAccount:$BUILD_SA --role=roles/artifactregistry.writer
# 验证：gcloud artifacts repositories describe quantlab --location=$REGION
# 撤回：gcloud artifacts repositories delete quantlab --location=$REGION

# ───────────────────────────────────────────────────────────────────────────────
# 6. 两个 Cloud Run Job（规格见 deploy/jobs.yaml）。先用占位镜像建，第一次构建（合并到 main）会换成真的
#    挂载选项：uid/gid 65534 = 镜像里的用户 nobody（否则写不了桶里的 FMP 流量账本）；
#    implicit-dirs：用存储接口写进去的对象没有"目录"对象，不开这个挂载的目录里看不见；
#    两个缓存 TTL 设 0：刚提交的新版本马上就能从挂载的目录读到（cutover.md 第 4 步用 probe 验证）
# ───────────────────────────────────────────────────────────────────────────────
MOUNT_OPTS="uid=65534;gid=65534;implicit-dirs;metadata-cache-ttl-secs=0;metadata-cache-negative-ttl-secs=0"
gcloud run jobs create quantlab-daily --region $REGION --image $PLACEHOLDER \
  --service-account $SA --execution-environment gen2 \
  --cpu 2 --memory 8Gi --task-timeout 2h --max-retries 0 --tasks 1 --parallelism 1 \
  --command python --args=-m,quantlab.jobs,daily \
  --set-env-vars QUANTLAB_DATA=/data,QUANTLAB_DATA_BUCKET=$BUCKET,QUANTLAB_GCP_PROJECT=$PROJECT,QUANTLAB_FMP_RATE=300 \
  --set-secrets QCLAB_DATABASE_URL=qclab-database-url:latest,QCLAB_API_TOKEN=qclab-api-token:latest,FMP_API_KEY=fmp-api-key:latest \
  --add-volume "name=data,type=cloud-storage,bucket=$BUCKET,mount-options=$MOUNT_OPTS" \
  --add-volume-mount volume=data,mount-path=/data
gcloud run jobs create quantlab-watchdog --region $REGION --image $PLACEHOLDER \
  --service-account $SA --cpu 1 --memory 1Gi --task-timeout 10m --max-retries 0 --tasks 1 \
  --command python --args=-m,quantlab.jobs,watchdog \
  --set-env-vars QUANTLAB_GCP_PROJECT=$PROJECT \
  --set-secrets QCLAB_DATABASE_URL=qclab-database-url:latest
for job in quantlab-daily quantlab-watchdog; do
  gcloud run jobs add-iam-policy-binding $job --region $REGION --member=serviceAccount:$SA --role=roles/run.invoker
done
# 验证：gcloud run jobs describe quantlab-daily --region $REGION --format='yaml(spec.template.spec.template.spec)'
# 撤回：gcloud run jobs delete quantlab-daily --region $REGION；gcloud run jobs delete quantlab-watchdog --region $REGION

# ───────────────────────────────────────────────────────────────────────────────
# 7. 构建账号的权限：更新服务和 Job、以 sa-quantlab 的身份部署、写构建日志
# ───────────────────────────────────────────────────────────────────────────────
gcloud projects add-iam-policy-binding $PROJECT --member=serviceAccount:$BUILD_SA --role=roles/run.developer
gcloud projects add-iam-policy-binding $PROJECT --member=serviceAccount:$BUILD_SA --role=roles/logging.logWriter
gcloud iam service-accounts add-iam-policy-binding $SA --member=serviceAccount:$BUILD_SA --role=roles/iam.serviceAccountUser
# 验证：gcloud projects get-iam-policy $PROJECT --flatten=bindings --filter="bindings.members:$BUILD_SA" --format='value(bindings.role)'
# 撤回：同样的命令把 add-iam-policy-binding 换成 remove-iam-policy-binding

# ───────────────────────────────────────────────────────────────────────────────
# 8. 服务 api-qc-lab 的账号也要能用 sa-quantlab（第一次以新配置部署时由构建账号完成，这里不改服务）
#    注意：这一步什么都不执行。服务的改动只在 cutover.md 第 6 步（不接流量）和第 7 步（切流量）
# ───────────────────────────────────────────────────────────────────────────────

# ───────────────────────────────────────────────────────────────────────────────
# 9. 构建触发器 quantlab-main（要在控制台里做：GitHub 仓库的授权只能在浏览器里点）
#    Cloud Build → 触发器 → 创建：
#      名字 quantlab-main；区域 global；事件"推送到分支"；仓库 allenyan513/quant-lab（第一次要"连接仓库"，
#      装 Cloud Build 的 GitHub 应用并授权这个仓库）；分支 ^main$；
#      配置"Cloud Build 配置文件"，位置 deploy/cloudbuild.yaml；
#      包含的文件：照 build-triggers.json 的 include 抄；忽略的文件：**/*.md；
#      替换变量 _SERVICE_MODE = next（接管完成后改成 traffic，cutover.md 第 12 步）；
#      服务账号 sa-quantlab-build
#    建好以后把真实的名字填回 build-triggers.json 的 where。
# 验证：gcloud builds triggers describe quantlab-main
# 撤回：gcloud builds triggers delete quantlab-main
# ───────────────────────────────────────────────────────────────────────────────

# 定时（deploy/scheduler.sh）和告警（deploy/alerts.sh）在接管线上时才建，见 cutover.md。
