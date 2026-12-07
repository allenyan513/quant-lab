---
paths:
  - "Dockerfile"
  - ".dockerignore"
  - ".github/**"
  - "web/wrangler.jsonc"
  - "web/worker/**"
  - "quantlab/jobs/**"
  - "quantlab/api/app.py"
  - "quantlab/core/settings.py"
  - ".env.example"
---

# Production: how it is deployed, what is configured, what to do when something breaks

The overview for people is `docs/how-it-works/1-architecture.md`, `4-daily-pipeline.md` and `9-accounts-and-permissions.md`; this file keeps the owner's runbook.

```
Cloud Scheduler, laptops ──> Cloud Run "api-quant-lab"  /tasks/* (daily pipeline), /api (console API),
                                                     /files (data entry point: teammates' machines download the master and add their runs' files here;
                                                     the daily result files results/<strategy>/<date>.json are read here too, quantlab/api/files.py)
Browser ──> Cloudflare Worker "quant-lab-console" (lab.sweetvaluelab.com)  homepage and sign-in pages at /, dashboard at /dashboard; /api forwarded to Cloud Run
        ──> QuantLab's own Neon Auth (Google, or email + password)  gets a JWT and calls /api with it (quantlab/api/identity.py)
Data: bucket quantlab-data-703253475033 (the master, not mounted)    Database: Neon project qclab, branch main, database qclab
```

- **Cloud Run is managed by the owner (Allen) by hand in the console**: config changes and rollbacks happen in the console. The repo has no deploy config; don't deploy from a local machine.
  After a merge to `main`, the console's "Continuous deployment" builds a new revision by itself (which paths trigger it is set in the console).
- **The Cloudflare Worker** is connected to the repo and builds by itself when `web/` changes on `main` (build command `pnpm run build:cf`, root directory `web`).
  By hand: `pnpm --dir web deploy:cf`. The image has no frontend, so opening `run.app/dashboard` directly and seeing "The frontend is not built yet" is expected.
  The old address `/console/...` answers 301 to `/dashboard/...` (Worker and service both).
  How the Worker handles `/api` (`web/worker/index.ts`): requests without `Authorization: Bearer` get a 401 at the edge;
  GETs on the `EDGE_CACHE` list (e.g. the feature library) are cached at the edge for 5 minutes keyed by "URL + hash of the token",
  with the response header `x-edge-cache: HIT|MISS`. Before adding an endpoint to the list, make sure it changes only when the pipeline finishes.
- **There is one copy of the data**: the master is in the bucket. The service works like a local machine: `QUANTLAB_DATA` is a directory on local disk acting as a cache of the master (`quantlab/data/mirror.py`):
  a file is downloaded from the bucket only when it is read; writes hold the pipeline lock, and a commit first pushes the new files to the bucket, then swaps the bucket's CURRENT. The bucket is not mounted.
- **One database, two accounts**: `qclab_writer` (owner of all tables; Cloud Run and the owner's `~/.config/quantlab/prod.env`),
  `qclab_member` (teammates, in the `.env` Allen hands out: can read all tables except the member list, and can only insert into and update `experiments` and insert into `backtest_curves`;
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
| `QUANTLAB_API_TOKEN` | The master token: Cloud Scheduler (`/tasks`, in the jobs' header), `/files`, and the dashboard (`/api`, the "master token" entry under the sign-in form, stored in the browser). Changing it means updating Cloud Run, the local `~/.config/quantlab/prod.env`, the scheduler jobs (rerun `scripts/scheduler.sh`), and entering it again in the console |
| `QUANTLAB_NEON_AUTH_URL` | QuantLab's own Neon Auth (see "Accounts" below): `https://ep-winter-waterfall-b7mk4e0o.neonauth.c-13.us-east-1.aws.neon.tech/qclab/auth`. Not set = the dashboard accepts only the master token. Until 2026-11-28 it was sweetvaluelab's shared one (`https://ep-wandering-water-aqttp7tz.neonauth.c-8.us-east-1.aws.neon.tech/neondb/auth`) |
| `QUANTLAB_ADMIN_EMAILS` | Emails that are admin on their first sign-in, comma-separated (the owner's). Everyone else joins as a member: can see everything, can't write. Later changes happen on the dashboard's Users page |
| ~~`QCLAB_INVITE_CODE`~~ | Gone since 2026-11-28 (anyone with a verified email may sign up). Delete it from the service; left there it is ignored |
| `QUANTLAB_READ_TOKEN` | The teammates' token (in the `.env` Allen hands out): can only call `/files`, to download data and to add the files of a registered run (`PUT /files/runs/…`, write-once). Not set = `/files` accepts only `QUANTLAB_API_TOKEN`. After changing it, send teammates a new `.env` |
| `QUANTLAB_FMP_API_KEY` | One key shared with the sweetvaluelab website |
| `QUANTLAB_DATA` / `QUANTLAB_DATA_ORIGIN` | `/tmp/quantlab-data` / `gs://quantlab-data-703253475033` |

## No cloud backtests (since 2026-11-29)

Backtests run on laptops (`ql backtest`); the runner service `quant-lab-runner` (2026-11-28) was removed with the site's Run backtest. A laptop
records the run in the database (member account) and sends its run directory through `PUT /files/runs/<run_id>/…` with `QUANTLAB_READ_TOKEN`:
only a run registered in `experiments`, write-once, nothing outside `runs/` (`quantlab/api/files.py`). To remove the old runner by hand: delete the
Cloud Run service `quant-lab-runner` and its service account `quantlab-runner`, and the variables `QCLAB_RUNNER_URL`, `QCLAB_RUNNER_TOKEN` on `api-quant-lab`.

## Accounts (Neon Auth, Google)

Since 2026-11-28 QuantLab has its own accounts, separate from sweetvaluelab.com: Neon Auth (managed Better Auth) on the Neon project qclab
(`rough-mouse-16052385`), branch main, database qclab. Address: `https://ep-winter-waterfall-b7mk4e0o.neonauth.c-13.us-east-1.aws.neon.tech/qclab/auth`
(in `web/src/lib/auth.ts`, `web/.env.production`, the teammates' `.env` for local work, and Cloud Run's `QUANTLAB_NEON_AUTH_URL`).

Sign-in: Google, or email + password. An email account is verified with a **6-digit code** Neon Auth emails at sign-up (and again on each sign-in
attempt while unverified; valid 15 minutes); a forgotten password gets a reset link (valid 1 hour). Who may enter and with which role is ours
(`lab_members`, `quantlab/api/identity.py`): any account with a verified email joins as a member on its first visit; admins change roles and disable
accounts on `/dashboard/users`. An account from the old shared Neon Auth keeps its row, role and disabled flag when the same email signs in again.

Neon Auth settings (Neon console → project qclab → Auth; set 2026-11-28):

| Setting | Value |
|---|---|
| Application name | `quant-lab` (shown in the emails) |
| Trusted domains | `https://lab.sweetvaluelab.com`; localhost allowed (local work) |
| Email & password | on; sign-up allowed; **verification required, by code (OTP)**, sent on sign-up and on sign-in; signed in after verifying; sessions revoked on password reset |
| Email provider | Neon's shared sender `auth@mail.myneon.app`, name `quant-lab`. Rate-limited and not for large volumes; codes and reset links work on it. To move to Resend: custom SMTP `smtp.resend.com:465`, user `resend`, password = a Resend API key, sender on a verified domain. No code change (codes work on both) |
| Google | Neon's shared credentials (Google's screen names Neon). Own OAuth client: Google Cloud → Credentials → OAuth client (Web), redirect URI as Neon's Google page shows, id and secret into that page |

Done at release (checked 2026-12-01): Cloud Run has `QUANTLAB_NEON_AUTH_URL` and no `QCLAB_INVITE_CODE`. After changing the auth setup, check: sign up with an email (the code arrives, the dashboard opens),
"Forgot password?" (the link arrives, the new password works), Continue with Google, and on `/dashboard/users` the owner's account shows as admin.

## Schedule (Cloud Scheduler, `scripts/scheduler.sh`)

Since 2026-11-27 (GitHub Actions ran out of minutes and stopped starting the jobs). Crons and time zone: `quantlab/jobs/schedule.py`, their only copy.

- `quantlab-daily`: US Eastern weekdays 17:00-22:30, every 30 minutes, `POST /tasks/daily/start`. It returns 202 within about 10 s; the run itself is a second request
  the service sends to its own `/tasks/daily`, which keeps CPU while in flight, up to the 3600 s request timeout (`quantlab/jobs/start.py`: Cloud Scheduler waits at most
  30 minutes, the pipeline takes about 40). The pipeline: update data → checks → suspects → features → coverage → one result file per live strategy
  (`results/<strategy>/<grading day>.json`, `quantlab/live/outputs.py`). Finished steps are skipped and a second run finds the lock taken ("busy"), so extra calls are harmless;
  when FMP is not complete it returns waiting and the next slot tries again. A strategy that fails makes the run "failed" (one `job_runs` record per try, product = strategy id) and is retried by the next call.
- `quantlab-watchdog`: 21:30 US Eastern on weekdays, `POST /tasks/watchdog`: if a strategy with outputs on (`outputs.enabled` in `strategies/<ID>/config.json`) has no result file
  for the next trading day, it fires a `deadline` alert.
- **Alert emails** (Cloud Monitoring, also made by the script): "quant-lab: pipeline alert" on any `QUANTLAB_ALERT` log line (`deadline`, `data_check_failed`),
  and "quant-lab: scheduled call failed" when a scheduler attempt fails or a `/tasks/` request returns 5xx.
- The jobs carry the master token in their Authorization header: after changing `QUANTLAB_API_TOKEN`, run `QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env ./scripts/scheduler.sh <email>` again.
- Pause / resume / run now: `gcloud scheduler jobs pause|resume|run quantlab-daily --location us-east1 --project default-allen`.
- Manual runs and backfills: `QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin job start daily --as-of <grading day>` (or `ql admin job start watchdog`); follow it on the dashboard's System › Pipeline page (it shows as a manual call).
- One pipeline run takes about 40 minutes, mostly data: prices and market caps each call FMP once per security (about 5,000).
- The old Cloud Scheduler jobs `qclab-*` in the project call the retired `api-qc-lab` service; they are not part of this.

## When something breaks

| Symptom | What to do |
|---|---|
| Deadline check failed (a live strategy has no result file in time) | The problem line says the last run of that strategy or the upstream step it is stuck on. If FMP is incomplete, wait; otherwise fix it, merge into `main`, then run it by hand (`ql admin job start daily --as-of <day>`) |
| `data_check_failed` | The data was not committed and no result files are written. The "Data is blocked" card at the top of the console overview (CLI `ql admin data blocked`) says which check is stuck, which security, how to unblock it, and which days need a manual backfill and in what order; a split that doesn't match no longer blocks: it quarantines that stock, judged under Data → Review. Results are in the `data_checks` table in the database. If an error is found only after the data was committed: `POST /tasks/rollback?version=<version>` |
| The service did not return normally | Check the Cloud Run logs |
| Need to pull the code of a release | Console → Revisions → Manage traffic, switch back to the previous one |

- `code_version` in run records: in the cloud it records the Cloud Run revision name (console builds don't write the commit hash into the image).
- The connection holding the pipeline lock sends `select 1` every 60 seconds (Neon kills transactions idle for 5 minutes).

## Not done yet

- The console doesn't start tasks: reruns and backfills are started by the owner with `ql admin job start daily --as-of <day>`, backtests locally with `ql backtest`
  (registered in the database and uploaded to the bucket when done, visible in the console). When a console button is really needed: an admin-only endpoint calling `/tasks/daily/start`.
