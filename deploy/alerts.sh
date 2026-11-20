#!/usr/bin/env bash
# 告警（docs/milestones/M5-cloud-ops.md 第 4 节、9.5 节）。逐节复制执行，不要整个跑。
#
# 代码里只做一件事：要人介入时打一行日志 {"severity": "ERROR", "message": "QUANTLAB_ALERT <种类>: <说明>"}
# （quantlab/jobs/alerts.py）。这里建一条基于日志的告警策略盯着它，命中就发邮件。种类只有三个：
# deadline（到点没发布）、data_check_failed（数据检查不过）、conflict（重跑和已发布的不同）。
echo "这个文件要一节一节复制执行，不要整个跑。" >&2
exit 1

PROJECT=default-allen
ALERT_EMAIL="<Allen 收告警的邮箱>"          # 执行前改成真的；不要把邮箱提交进 git

# ── 1. 通知渠道：邮件 ───────────────────────────────────────────────────────────
gcloud beta monitoring channels create --project $PROJECT --display-name="quant-lab 告警（Allen）" \
  --type=email --channel-labels=email_address="$ALERT_EMAIL"
CHANNEL=$(gcloud beta monitoring channels list --project $PROJECT \
  --filter='displayName="quant-lab 告警（Allen）"' --format='value(name)')
# 验证：echo $CHANNEL（形如 projects/default-allen/notificationChannels/123…）
# 撤回：gcloud beta monitoring channels delete $CHANNEL

# ── 2. 告警策略 quantlab-alert：日志里出现 QUANTLAB_ALERT 就通知；同一条 6 小时内不重复 ──────
cat > /tmp/quantlab-alert-policy.json <<JSON
{
  "displayName": "quantlab-alert",
  "combiner": "OR",
  "conditions": [{
    "displayName": "任务日志里出现 QUANTLAB_ALERT",
    "conditionMatchedLog": {
      "filter": "resource.type=\"cloud_run_job\" AND resource.labels.job_name=~\"^quantlab-\" AND jsonPayload.message=~\"^QUANTLAB_ALERT\"",
      "labelExtractors": {"alert": "EXTRACT(jsonPayload.alert)"}
    }
  }],
  "alertStrategy": {"notificationRateLimit": {"period": "21600s"}, "autoClose": "86400s"},
  "notificationChannels": ["$CHANNEL"],
  "documentation": {
    "mimeType": "text/markdown",
    "content": "quant-lab 的任务要人介入。日志里搜 QUANTLAB_ALERT 看具体是哪一种，处理办法见仓库的 deploy/README.md（deadline / data_check_failed / conflict 各有一节）。"
  }
}
JSON
gcloud alpha monitoring policies create --project $PROJECT --policy-from-file=/tmp/quantlab-alert-policy.json
# 验证（cutover.md 的验收要求真的触发一次）：在截止时间之前手动跑一次截止检查，那时还没发布，应该收到邮件：
#   gcloud run jobs execute quantlab-watchdog --region us-east1 --wait
# 撤回：gcloud alpha monitoring policies list --filter='displayName="quantlab-alert"' --format='value(name)'
#       然后 gcloud alpha monitoring policies delete <名字>

# ── 3.（B 阶段，可选）预算告警：每月 $50，到 50%、90%、100% 各发一封邮件（PRD 的 D4）──────
# BILLING=$(gcloud billing projects describe $PROJECT --format='value(billingAccountName)' | sed 's#billingAccounts/##')
# gcloud billing budgets create --billing-account=$BILLING --display-name="quant-lab 每月预算" \
#   --budget-amount=50USD --filter-projects=projects/$PROJECT \
#   --threshold-rule=percent=0.5 --threshold-rule=percent=0.9 --threshold-rule=percent=1.0
