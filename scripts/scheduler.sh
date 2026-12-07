#!/usr/bin/env bash
# Cloud Scheduler for the daily pipeline, and the alert emails (2026-11-27: replaces .github/workflows/daily.yml, whose Actions minutes ran out).
# Run by the owner, who has ~/.config/quantlab/prod.env (the master token goes into the jobs' Authorization header). Safe to run again: it updates what exists.
#
#   QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env ./scripts/scheduler.sh <alert email>
#   DRY_RUN=1 ./scripts/scheduler.sh <alert email>      # print what it would do, token hidden, change nothing
#
# What it sets up, in project default-allen, region us-east1:
#   quantlab-daily      POST <service>/tasks/daily/start on the cron below (returns 202 at once; the run goes on in the service, jobs/start.py)
#   quantlab-watchdog   POST <service>/tasks/watchdog (the deadline check, a few seconds)
#   alert email         "quant-lab: pipeline alert": any QUANTLAB_ALERT log line (jobs/alerts.py: deadline, data_check_failed)
#                       "quant-lab: scheduled call failed": a scheduler attempt that failed, or a /tasks/ request that returned 5xx
# The crons and the time zone come from quantlab/jobs/schedule.py, their only copy.
#
# Pause / resume / run now:
#   gcloud scheduler jobs pause  quantlab-daily --location us-east1 --project default-allen
#   gcloud scheduler jobs resume quantlab-daily --location us-east1 --project default-allen
#   gcloud scheduler jobs run    quantlab-daily --location us-east1 --project default-allen
# A past grading day: QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin job start daily --as-of <day>
set -euo pipefail
cd "$(dirname "$0")/.."

PROJECT=default-allen
LOCATION=us-east1
SERVICE=api-quant-lab
EMAIL="${1:?usage: scripts/scheduler.sh <alert email>}"
DRY="${DRY_RUN:-}"
if [[ -n $DRY ]]; then export QUANTLAB_ENV_FILE=""; else export QUANTLAB_ENV_FILE="${QUANTLAB_ENV_FILE:-$HOME/.config/quantlab/prod.env}"; fi

eval "$(uv run --quiet python - <<'PY'
import shlex

from quantlab.core import settings
from quantlab.jobs import schedule

s = settings.load()
values = {"URL": s.api_url, "TOKEN": s.api_token or "", "DAILY_CRON": schedule.DAILY_CRON,
          "WATCHDOG_CRON": schedule.WATCHDOG_CRON, "TZ_NAME": schedule.TIME_ZONE}
for k, v in values.items():
    print(f"{k}={shlex.quote(v)}")
PY
)"
if [[ -z $TOKEN ]]; then
  [[ -n $DRY ]] || { echo "No QUANTLAB_API_TOKEN: run with QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env" >&2; exit 1; }
  TOKEN="(token)"
fi

run() {   # run a gcloud command, or print it (token hidden) in a dry run
  if [[ -n $DRY ]]; then printf '%q ' "$@" | sed "s/${TOKEN//\//\\/}/(token)/g"; echo; else "$@" >/dev/null; fi
}

job() {   # name cron path attempt-deadline: create the scheduler job, or update it if it exists
  local name=$1 cron=$2 path=$3 deadline=$4
  local common=(--location="$LOCATION" --project="$PROJECT" --schedule="$cron" --time-zone="$TZ_NAME" --uri="$URL$path"
                --http-method=POST --attempt-deadline="$deadline" --max-retry-attempts=0 --quiet)
  if [[ -z $DRY ]] && gcloud scheduler jobs describe "$name" --location="$LOCATION" --project="$PROJECT" >/dev/null 2>&1; then
    run gcloud scheduler jobs update http "$name" "${common[@]}" --update-headers="Authorization=Bearer $TOKEN"
  else
    run gcloud scheduler jobs create http "$name" "${common[@]}" --headers="Authorization=Bearer $TOKEN"
  fi
  echo "job $name: $cron ($TZ_NAME) -> POST $URL$path"
}

# The scheduler waits 60 s on /tasks/daily/start (it answers in about 10) and 5 minutes on the watchdog. No retries: the next slot is the retry.
job quantlab-daily "$DAILY_CRON" /tasks/daily/start 60s
job quantlab-watchdog "$WATCHDOG_CRON" /tasks/watchdog 300s

# -- alert emails --
if [[ -n $DRY ]]; then
  CHANNEL="projects/$PROJECT/notificationChannels/(email channel for $EMAIL)"
else
  CHANNEL=$(gcloud beta monitoring channels list --project="$PROJECT" --filter="type=\"email\" AND labels.email_address=\"$EMAIL\"" --format='value(name)' | head -1)
  if [[ -z $CHANNEL ]]; then
    CHANNEL=$(gcloud beta monitoring channels create --project="$PROJECT" --display-name="quant-lab alerts" --type=email \
              --channel-labels=email_address="$EMAIL" --format='value(name)')
  fi
fi
echo "alert channel: $CHANNEL"

policy() {   # display-name log-filter documentation: create the log-match alert policy unless one with this name exists
  local name=$1 filter=$2 doc=$3 file
  if [[ -z $DRY ]] && [[ -n $(gcloud beta monitoring policies list --project="$PROJECT" --filter="displayName=\"$name\"" --format='value(name)') ]]; then
    echo "alert policy exists: $name"
    return
  fi
  file=$(mktemp)
  NAME="$name" FILTER="$filter" DOC="$doc" CHANNEL="$CHANNEL" python3 - >"$file" <<'PY'
import json, os
print(json.dumps({
    "displayName": os.environ["NAME"],
    "documentation": {"content": os.environ["DOC"], "mimeType": "text/markdown"},
    "combiner": "OR",
    "conditions": [{"displayName": os.environ["NAME"], "conditionMatchedLog": {"filter": os.environ["FILTER"]}}],
    "alertStrategy": {"notificationRateLimit": {"period": "300s"}, "autoClose": "1800s"},
    "notificationChannels": [os.environ["CHANNEL"]],
}))
PY
  if [[ -n $DRY ]]; then echo "would create alert policy:"; cat "$file"; echo; else
    gcloud beta monitoring policies create --project="$PROJECT" --policy-from-file="$file" --format='value(name)' >/dev/null
    echo "alert policy created: $name"
  fi
  rm -f "$file"
}

policy "quant-lab: pipeline alert" \
  "resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"$SERVICE\" AND jsonPayload.alert:*" \
  "The pipeline or the deadline check needs a person (quantlab/jobs/alerts.py): a live strategy has no result file at the deadline, or a blocking data check failed. Open the console overview."
policy "quant-lab: scheduled call failed" \
  "(resource.type=\"cloud_scheduler_job\" AND resource.labels.job_id=(\"quantlab-daily\" OR \"quantlab-watchdog\") AND severity>=ERROR) OR (resource.type=\"cloud_run_revision\" AND resource.labels.service_name=\"$SERVICE\" AND httpRequest.requestUrl=~\"/tasks/\" AND httpRequest.status>=500)" \
  "A scheduled call to the service failed, or a /tasks/ request returned 5xx. Check the Cloud Run logs of $SERVICE."
