---
paths:
  - "Dockerfile"
  - ".dockerignore"
  - ".github/**"
  - "quantlab/jobs/**"
  - "quantlab/cloud/**"
  - "quantlab/core/settings.py"
  - ".env.example"
---

# The owner's cloud deployment (optional): how it is deployed, what is configured, what to do when something breaks

QuantLab runs on a laptop without any of this. The cloud part is optional (`quantlab/cloud/`, installed with `uv sync --extra cloud`);
Allen runs it so that his other projects can read the daily result files. The page for people is `docs/how-it-works/9-cloud-deployment.md`;
this file keeps the owner's runbook.

```
Cloud Scheduler, laptops ──> Cloud Run "api-quant-lab"  /tasks/* (daily pipeline, quantlab/cloud/tasks.py),
                                                     /files (the daily result files results/<strategy>/<date>.json only, read-only, quantlab/cloud/files.py)
Data: bucket quantlab-data-703253475033 (the master, not mounted). No database (since 2026-12-14).
```

- **Cloud Run is managed by the owner (Allen) by hand in the console**: config changes and rollbacks happen in the console. The repo has no deploy config; don't deploy from a local machine.
  After a merge to `main`, the console's "Continuous deployment" builds a new revision from the `Dockerfile` (which paths trigger it is set in the console).
  The image installs the `cloud` extra and starts `uvicorn quantlab.cloud.app:app`.
- **The website is gone (2026-12-07)**: git tag `web-last` has it. The Cloudflare Worker `quant-lab-console` (lab.sweetvaluelab.com) still serves the last build until the owner disables it.
- **The bucket holds the master copy**: the service runs in cloud mode (`QUANTLAB_MODE=cloud`, set by the `Dockerfile`; with `QUANTLAB_DATA_ORIGIN=gs://…`), as does a laptop working on the bucket: `QUANTLAB_DATA` is a directory on local disk acting as a cache of the master (`quantlab/data/mirror.py`):
  a file is downloaded from the bucket only when it is read; writes hold the pipeline lock (the object `locks/pipeline` in the bucket, with a heartbeat, `quantlab/data/lock.py`),
  and a commit first pushes the new files to the bucket, then swaps the bucket's CURRENT.
- **What the database used to keep is files beside the data, in the bucket** (`quantlab/data/notes.py`): run records `jobs/runs/<day>.json`, check results `jobs/checks/<day>.json`
  and `jobs/checks/last.json`, issues to review `jobs/issues.json`, review verdicts `reviews.csv`.
- **Nobody else reads the data**: the data is FMP's and is never handed out. `/files` serves only `results/`.
- `dev` goes into `main` only when Allen says so (CLAUDE.md, "Who can do what"). Merge during the day: the schedule starts at 17:00 ET, and the service must switch to the new code first.

## Leaving the database (one-time, with the release that carries it)

Before merging the release that removed Postgres (2026-12-14), in this order:

1. Copy the review verdicts out of Neon into the bucket (the open `data_issues` are not carried over: the checks find them again):
   `psql "$URL" -c "\copy (select kind, sid, day, verdict, set_by, note, set_at from data_reviews order by kind, sid, day) to 'reviews.csv' csv header"`,
   then `gcloud storage cp reviews.csv gs://quantlab-data-703253475033/reviews.csv`.
2. Merge; the new revision starts with `uvicorn quantlab.cloud.app:app` (the `Dockerfile` CMD; if the console overrides the container command, change it there too) in cloud mode (`QUANTLAB_MODE=cloud`, also from the `Dockerfile`). Delete `QUANTLAB_DATABASE_URL` from the service: left there it is ignored.
3. After a few nights of good runs, stop the old Neon project (or delete it) in the Neon console.

## Cloud Run service config (if you change it in the console, come back and update this table)

| Item | Value |
|---|---|
| Project / region / service | `default-allen` / `us-east1` / `api-quant-lab`, URL `https://api-quant-lab-703253475033.us-east1.run.app` |
| Authentication | Allow unauthenticated invocations (the app does its own auth) |
| CPU / memory | 2 / 8 GiB |
| Request timeout | 3600 seconds (`/tasks/daily` is synchronous; the default 300 seconds would cut it off midway) |
| Execution environment / billing / min instances | Default / request-based / 0 |
| Volumes | None. The data directory is on the instance's local disk (uses memory), and only files that are used get downloaded: about 1 GB a day for the pipeline |

Environment variables (names exactly as written; what each is: the docstring of `quantlab/core/settings.py`):

| Name | Value |
|---|---|
| `QUANTLAB_API_TOKEN` | The master token: Cloud Scheduler (`/tasks`, in the jobs' header) and `/files`. Changing it means updating Cloud Run, the local `~/.config/quantlab/prod.env` and the scheduler jobs (rerun `scripts/scheduler.sh`) |
| `QUANTLAB_READ_TOKEN` | The token Allen's other projects use to read the daily result files from `/files`. Not set = `/files` accepts only `QUANTLAB_API_TOKEN` |
| `QUANTLAB_FMP_API_KEY` | One key shared with the sweetvaluelab website |
| `QUANTLAB_DATA` / `QUANTLAB_DATA_ORIGIN` | `/tmp/quantlab-data` / `gs://quantlab-data-703253475033` |
| `QUANTLAB_MODE` | `cloud`, from the image (`Dockerfile`): nothing to set in the console. Cloud mode refuses to start without `QUANTLAB_DATA_ORIGIN` |
| ~~`QUANTLAB_DATABASE_URL`~~ | Gone with the database (2026-12-14). Delete it from the service; left there it is ignored |
| ~~`QUANTLAB_NEON_AUTH_URL`~~, ~~`QUANTLAB_ADMIN_EMAILS`~~ | Gone with the website (2026-12-07). Delete them; left there they are ignored |

## Schedule (Cloud Scheduler, `scripts/scheduler.sh`)

Crons and time zone: `quantlab/jobs/schedule.py`, their only copy.

- `quantlab-daily`: US Eastern weekdays 17:00-22:30, every 30 minutes, `POST /tasks/daily/start`. It returns 202 within about 10 s; the run itself is a second request
  the service sends to its own `/tasks/daily`, which keeps CPU while in flight, up to the 3600 s request timeout (`quantlab/cloud/start.py`). The pipeline: update data → checks →
  features → one result file per live strategy (`results/<strategy>/<grading day>.json`, `quantlab/live/outputs.py`). Finished steps are skipped and a second run finds the lock taken ("busy"),
  so extra calls are harmless; when FMP is not complete it returns waiting and the next slot tries again. A strategy that fails makes the run "failed" (one run record per try,
  product = strategy id) and is retried by the next call.
- `quantlab-watchdog`: 21:30 US Eastern on weekdays, `POST /tasks/watchdog`: if a strategy with outputs on has no result file for the next trading day, it fires a `deadline` alert.
- **Alert emails** (Cloud Monitoring, also made by the script): "quant-lab: pipeline alert" on any `QUANTLAB_ALERT` log line (`deadline`, `data_check_failed`),
  and "quant-lab: scheduled call failed" when a scheduler attempt fails or a `/tasks/` request returns 5xx.
- The jobs carry the master token in their Authorization header: after changing `QUANTLAB_API_TOKEN`, run `QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env ./scripts/scheduler.sh <email>` again.
- Pause / resume / run now: `gcloud scheduler jobs pause|resume|run quantlab-daily --location us-east1 --project default-allen`.
- Manual runs and backfills: `QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin job start daily --as-of <grading day>` (or `ql admin job start watchdog`); the run records are
  `jobs/runs/<day>.json` in the bucket.
- One pipeline run takes about 40 minutes, mostly data: prices and market caps each call FMP once per security (about 5,000).

## When something breaks

| Symptom | What to do |
|---|---|
| Deadline check failed (a live strategy has no result file in time) | The problem line says the last run of that strategy or the upstream step it is stuck on. If FMP is incomplete, wait; otherwise fix it, merge into `main`, then run it by hand (`ql admin job start daily --as-of <day>`) |
| `data_check_failed` | The data was not committed and no result files are written. `ql admin data blocked` (with `prod.env`) says which check is stuck, which security, how to unblock it, and which days need a manual backfill and in what order; suspect values never stop it (they are left out by default, `quantlab/data/settle.py`). If an error is found only after the data was committed: `POST /tasks/rollback?version=<version>` |
| The pipeline lock looks stuck | A holder that stops beating for 5 minutes is taken over by the next run (`lock.taken_over` in the logs). Nothing to do by hand |
| The service did not return normally | Check the Cloud Run logs |
| Need to pull the code of a release | Console → Revisions → Manage traffic, switch back to the previous one |

- `code_version` in run records: in the cloud it records the Cloud Run revision name (console builds don't write the commit hash into the image).
