---
paths:
  - "Dockerfile"
  - ".dockerignore"
  - ".github/**"
  - "quantlab/jobs/**"
  - "quantlab/api/app.py"
  - "quantlab/core/settings.py"
  - ".env.example"
---

# Production: how it is deployed, what is configured, what to do when something breaks

The overview for people is `docs/how-it-works/1-architecture.md`, `4-daily-pipeline.md` and `9-accounts-and-permissions.md`; this file keeps the owner's runbook.

```
Cloud Scheduler, laptops ──> Cloud Run "api-quant-lab"  /tasks/* (daily pipeline),
                                                     /files (data entry point: teammates' machines download the master and add their runs' files here;
                                                     the daily result files results/<strategy>/<date>.json are read here too, quantlab/api/files.py)
Data: bucket quantlab-data-703253475033 (the master, not mounted)    Database: Neon project qclab, branch main, database qclab
```

- **Cloud Run is managed by the owner (Allen) by hand in the console**: config changes and rollbacks happen in the console. The repo has no deploy config; don't deploy from a local machine.
  After a merge to `main`, the console's "Continuous deployment" builds a new revision by itself (which paths trigger it is set in the console).
- **The website is gone (2026-12-07)**: `web/`, the dashboard API and sign-in were removed for the course submission; git tag `web-last` has them.
  The Cloudflare Worker `quant-lab-console` (lab.sweetvaluelab.com) still serves the last build until the owner disables it in the Cloudflare console.
- **There is one copy of the data**: the master is in the bucket. The service works like a local machine: `QUANTLAB_DATA` is a directory on local disk acting as a cache of the master (`quantlab/data/mirror.py`):
  a file is downloaded from the bucket only when it is read; writes hold the pipeline lock, and a commit first pushes the new files to the bucket, then swaps the bucket's CURRENT. The bucket is not mounted.
- **One database, two accounts**: `qclab_writer` (owner of all tables; Cloud Run and the owner's `~/.config/quantlab/prod.env`),
  `qclab_member` (teammates, in the `.env` Allen hands out: can read all tables except the member list, and can only insert into and update `experiments` (study registrations) and insert into `backtest_curves` (unused since 2026-12-07);
  tables created later are readable automatically, and tables teammates must write get their own grant in the migration). The image has no `.env*` at all (`.dockerignore` is a whitelist),
  so variables not set on Cloud Run are not filled in from any file; the database must be configured in the console.
- `dev` goes into `main` only when Allen says so (CLAUDE.md, "Who can do what"). Merge during the day: the schedule starts at 17:00 ET, and the service must switch to the new code first.
- **A release that carries a new `sql/` file**: migrate first, by hand, then merge. `QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin db status` shows what hasn't run,
  `... ql admin db migrate` runs it. The service never migrates at startup (2026-11-27: it cost 0.3-2.9 s of every cold start). Migrations only add, so the running old code is unaffected;
  if one is forgotten, the new code fails where it needs it and the nightly deadline check reports `database migrations not run yet` (the Cloud Monitoring alert "quant-lab: pipeline alert" emails).

## Cloud Run service config (if you change it in the console, come back and update this table)

| Item | Value |
|---|---|
| Project / region / service | `default-allen` / `us-east1` / `api-quant-lab`, URL `https://api-quant-lab-703253475033.us-east1.run.app` |
| Authentication | Allow unauthenticated invocations (the app does its own auth) |
| CPU / memory | 2 / 8 GiB |
| Request timeout | 3600 seconds (`/tasks/daily` is synchronous; the default 300 seconds would cut it off midway) |
| Execution environment / billing / min instances | Default (Cloud Run picks; second generation was only needed to mount the bucket, which stopped on 11-22; first generation measured no faster on 11-27) / request-based / 0 |
| Volumes | None. The data directory is on the instance's local disk (uses memory), and only files that are used get downloaded: about 1 GB a day for the pipeline |

Environment variables (names exactly as written; what each is: the docstring of `quantlab/core/settings.py`). Since 2026-12-06 every name
starts with `QUANTLAB_`: before releasing that change, rename on Cloud Run `QCLAB_DATABASE_URL`, `QCLAB_API_TOKEN`, `QCLAB_READ_TOKEN`,
`QCLAB_NEON_AUTH_URL`, `QCLAB_ADMIN_EMAILS` and `FMP_API_KEY` to their `QUANTLAB_` names, and delete `QUANTLAB_FMP_RATE` (now `FMP_RATE = 600` in the code):

| Name | Value |
|---|---|
| `QUANTLAB_DATABASE_URL` | The Neon connection string; **the role must be `qclab_writer`** (the pipeline writes `job_runs`, `data_checks`…). The service does not migrate at startup (see the release steps above) |
| `QUANTLAB_API_TOKEN` | The master token: Cloud Scheduler (`/tasks`, in the jobs' header) and `/files`. Changing it means updating Cloud Run, the local `~/.config/quantlab/prod.env` and the scheduler jobs (rerun `scripts/scheduler.sh`) |
| ~~`QUANTLAB_NEON_AUTH_URL`~~, ~~`QUANTLAB_ADMIN_EMAILS`~~ | Gone with the website (2026-12-07). Delete them from the service; left there they are ignored |
| ~~`QCLAB_INVITE_CODE`~~ | Gone since 2026-11-28 (anyone with a verified email may sign up). Delete it from the service; left there it is ignored |
| `QUANTLAB_READ_TOKEN` | The teammates' token (in the `.env` Allen hands out): can only call `/files`, to download data and to add the files of a registered run (`PUT /files/runs/…`, write-once). Not set = `/files` accepts only `QUANTLAB_API_TOKEN`. After changing it, send teammates a new `.env` |
| `QUANTLAB_FMP_API_KEY` | One key shared with the sweetvaluelab website |
| `QUANTLAB_DATA` / `QUANTLAB_DATA_ORIGIN` | `/tmp/quantlab-data` / `gs://quantlab-data-703253475033` |

## No cloud backtests (since 2026-11-29)

Backtests run on laptops (`ql backtest`) and stay there (sharing them was removed on 2026-12-07); the runner service `quant-lab-runner` (2026-11-28) was removed with the site's Run backtest.
A study records itself in the database (member account) and sends its run directory through `PUT /files/runs/<run_id>/…` with `QUANTLAB_READ_TOKEN`:
only a run registered in `experiments`, write-once, nothing outside `runs/` (`quantlab/api/files.py`). To remove the old runner by hand: delete the
Cloud Run service `quant-lab-runner` and its service account `quantlab-runner`, and the variables `QCLAB_RUNNER_URL`, `QCLAB_RUNNER_TOKEN` on `api-quant-lab`.

## Accounts (gone with the website)

Sign-in (Neon Auth on the Neon project qclab, Google or email + password, roles in `lab_members`) went with the website on 2026-12-07; git tag `web-last` has it.
The `lab_members` table stays in the database, unused. To turn Neon Auth off: Neon console → project qclab → Auth.

## Schedule (Cloud Scheduler, `scripts/scheduler.sh`)

Since 2026-11-27 (GitHub Actions ran out of minutes and stopped starting the jobs). Crons and time zone: `quantlab/jobs/schedule.py`, their only copy.

- `quantlab-daily`: US Eastern weekdays 17:00-22:30, every 30 minutes, `POST /tasks/daily/start`. It returns 202 within about 10 s; the run itself is a second request
  the service sends to its own `/tasks/daily`, which keeps CPU while in flight, up to the 3600 s request timeout (`quantlab/jobs/start.py`: Cloud Scheduler waits at most
  30 minutes, the pipeline takes about 40). The pipeline: update data → checks → features → one result file per live strategy
  (`results/<strategy>/<grading day>.json`, `quantlab/live/outputs.py`). Finished steps are skipped and a second run finds the lock taken ("busy"), so extra calls are harmless;
  when FMP is not complete it returns waiting and the next slot tries again. A strategy that fails makes the run "failed" (one `job_runs` record per try, product = strategy id) and is retried by the next call.
- `quantlab-watchdog`: 21:30 US Eastern on weekdays, `POST /tasks/watchdog`: if a strategy with outputs on (`outputs.enabled` in `strategies/<ID>/config.json`) has no result file
  for the next trading day, it fires a `deadline` alert.
- **Alert emails** (Cloud Monitoring, also made by the script): "quant-lab: pipeline alert" on any `QUANTLAB_ALERT` log line (`deadline`, `data_check_failed`),
  and "quant-lab: scheduled call failed" when a scheduler attempt fails or a `/tasks/` request returns 5xx.
- The jobs carry the master token in their Authorization header: after changing `QUANTLAB_API_TOKEN`, run `QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env ./scripts/scheduler.sh <email>` again.
- Pause / resume / run now: `gcloud scheduler jobs pause|resume|run quantlab-daily --location us-east1 --project default-allen`.
- Manual runs and backfills: `QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin job start daily --as-of <grading day>` (or `ql admin job start watchdog`); its records are in the `task_calls` and `job_runs` tables.
- One pipeline run takes about 40 minutes, mostly data: prices and market caps each call FMP once per security (about 5,000).
- The old Cloud Scheduler jobs `qclab-*` in the project call the retired `api-qc-lab` service; they are not part of this.

## When something breaks

| Symptom | What to do |
|---|---|
| Deadline check failed (a live strategy has no result file in time) | The problem line says the last run of that strategy or the upstream step it is stuck on. If FMP is incomplete, wait; otherwise fix it, merge into `main`, then run it by hand (`ql admin job start daily --as-of <day>`) |
| `data_check_failed` | The data was not committed and no result files are written. `ql admin data blocked` says which check is stuck, which security, how to unblock it, and which days need a manual backfill and in what order; a split that doesn't match no longer blocks: it quarantines that stock, judged with `ql admin data review`. Results are in the `data_checks` table in the database. If an error is found only after the data was committed: `POST /tasks/rollback?version=<version>` |
| The service did not return normally | Check the Cloud Run logs |
| Need to pull the code of a release | Console → Revisions → Manage traffic, switch back to the previous one |

- `code_version` in run records: in the cloud it records the Cloud Run revision name (console builds don't write the commit hash into the image).
- The connection holding the pipeline lock sends `select 1` every 60 seconds (Neon kills transactions idle for 5 minutes).
