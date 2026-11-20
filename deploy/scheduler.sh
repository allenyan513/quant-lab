#!/usr/bin/env bash
# 定时任务（docs/milestones/M5-cloud-ops.md 第 6 节）。在 cutover.md 第 12 步执行，**先停旧的再建新的**，
# 否则新旧两边会给同一天发布。逐节复制执行，不要整个跑。
echo "这个文件要一节一节复制执行，不要整个跑。" >&2
exit 1

PROJECT=default-allen
REGION=us-east1
SA=sa-quantlab@$PROJECT.iam.gserviceaccount.com
RUN_API=https://run.googleapis.com/v2/projects/$PROJECT/locations/$REGION/jobs

# ── 1. 停旧的（要 Allen 点头；暂停可以随时恢复，不删）────────────────────────────
gcloud scheduler jobs pause qclab-grades   --location $REGION --project $PROJECT
gcloud scheduler jobs pause qclab-datasets --location $REGION --project $PROJECT
# 验证：gcloud scheduler jobs list --location $REGION --project $PROJECT --format='table(name,state,schedule)'
# 撤回：gcloud scheduler jobs resume <名字> --location $REGION --project $PROJECT

# ── 2. 每日流水线：美东周一到周五 18:00–22:30 每 30 分钟 ──────────────────────────
# 用 America/New_York 时区：夏令时冬令时都是收盘后 2 小时开始。周五晚上那几次是给下周一评级；
# 周末和假日不用特殊处理（流水线自己按日历算评级日，做完了的步骤都跳过）。
# 18:00 比方案里写的 18:30 早半小时：多一次空跑（FMP 还没到齐就是 waiting），换来更早发布。
gcloud scheduler jobs create http quantlab-daily --location $REGION --project $PROJECT \
  --schedule="*/30 18-22 * * 1-5" --time-zone="America/New_York" \
  --uri="$RUN_API/quantlab-daily:run" --http-method=POST \
  --oauth-service-account-email=$SA --attempt-deadline=60s --max-retry-attempts=0 \
  --description="quant-lab 每日流水线（deploy/scheduler.sh）"
# 验证：gcloud scheduler jobs run quantlab-daily --location $REGION --project $PROJECT
#       然后 gcloud run jobs executions list --job quantlab-daily --region $REGION --limit 1
# 撤回：gcloud scheduler jobs pause quantlab-daily --location $REGION --project $PROJECT

# ── 3. 截止检查：美东周一到周五 21:30 ─────────────────────────────────────────────
# 网站在 UTC 03:00 重建页面（冬令时是美东 22:00），所以 21:30 还没发布就要人来看
gcloud scheduler jobs create http quantlab-watchdog --location $REGION --project $PROJECT \
  --schedule="30 21 * * 1-5" --time-zone="America/New_York" \
  --uri="$RUN_API/quantlab-watchdog:run" --http-method=POST \
  --oauth-service-account-email=$SA --attempt-deadline=60s --max-retry-attempts=0 \
  --description="quant-lab 截止检查（deploy/scheduler.sh）"
# 验证：gcloud scheduler jobs run quantlab-watchdog …，看日志里有没有 jobs.watchdog.done
# 撤回：gcloud scheduler jobs pause quantlab-watchdog --location $REGION --project $PROJECT

# ── 4. 观察 5 个交易日都正常以后：删掉旧的两个定时（cutover.md 第 13 步之后）──────────
# gcloud scheduler jobs delete qclab-grades   --location $REGION --project $PROJECT
# gcloud scheduler jobs delete qclab-datasets --location $REGION --project $PROJECT
