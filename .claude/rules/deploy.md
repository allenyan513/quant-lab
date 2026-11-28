---
paths:
  - "Dockerfile"
  - ".dockerignore"
  - "build-triggers.json"
  - ".github/**"
  - "web/wrangler.jsonc"
  - "web/worker/**"
  - "quantlab/jobs/**"
  - "quantlab/api/app.py"
  - "quantlab/core/settings.py"
  - ".env.example"
---

# Production: how it is deployed, what is configured, what to do when something breaks

```
Website backend, Cloud Scheduler ──> Cloud Run "api-quant-lab"  /tasks/* (daily pipeline), /api (console API),
                                                     /files (read-only data entry point: teammates' machines download the master from here, and the website
                                                     reads the daily result files results/<strategy>/<date>.json, quantlab/api/files.py)
Browser ──> Cloudflare Worker "quant-lab-console" (lab.sweetvaluelab.com)  homepage and sign-in pages at /, dashboard at /dashboard; /api forwarded to Cloud Run
        ──> quant-lab's own Neon Auth (Google, or email + password; emails sent through Resend)  gets a JWT and calls /api with it (quantlab/api/identity.py)
Data: bucket quantlab-data-703253475033 (the master, not mounted)    Database: Neon project qclab, branch main, database qclab
```

- **Cloud Run is managed by the owner (Allen) by hand in the console**: config changes and rollbacks happen in the console. The repo has no deploy config; don't deploy from a local machine.
  After a merge to `main`, the console's "Continuous deployment" builds a new revision by itself (which paths trigger it: `build-triggers.json`, a copy of the console setting).
- **The Cloudflare Worker** is connected to the repo and builds by itself when `web/` changes on `main` (build command `pnpm run build:cf`, root directory `web`).
  By hand: `pnpm --dir web deploy:cf`. The image has no frontend, so opening `run.app/dashboard` directly and seeing "The frontend is not built yet" is expected.
  The old address `/console/...` answers 301 to `/dashboard/...` (Worker and service both).
  How the Worker handles `/api` (`web/worker/index.ts`): requests without `Authorization: Bearer` get a 401 at the edge;
  GETs on the `EDGE_CACHE` list (e.g. the factor library) are cached at the edge for 5 minutes keyed by "URL + hash of the token",
  with the response header `x-edge-cache: HIT|MISS`. Before adding an endpoint to the list, make sure it changes only when the pipeline finishes.
- **There is one copy of the data**: the master is in the bucket. The service works like a local machine: `QUANTLAB_DATA` is a directory on local disk acting as a cache of the master (`quantlab/data/mirror.py`):
  a file is downloaded from the bucket only when it is read; writes hold the pipeline lock, and a commit first pushes the new files to the bucket, then swaps the bucket's CURRENT. The bucket is not mounted.
- **One database, two accounts**: `qclab_writer` (owner of all tables; Cloud Run and the owner's `.env.prod`),
  `qclab_member` (teammates, written in `.env.dev`: can read all tables except the member list, and can only insert into and update `experiments`;
  tables created later are readable automatically, and tables teammates must write get their own grant in the migration). The image has no `.env*` at all (`.dockerignore` is a whitelist),
  so variables not set on Cloud Run are not filled in from `.env.dev`; the database must be configured in the console.
- `dev` goes into `main` only when Allen says so (CLAUDE.md, "Who can do what"). Merge during the day: the schedule starts at 17:00 ET, and the service must switch to the new code first.
- **A release that carries a new `sql/` file**: migrate first, by hand, then merge. `QUANTLAB_ENV_FILE=.env.prod uv run ql db status` shows what hasn't run,
  `... ql db migrate` runs it. The service never migrates at startup (2026-11-27: it cost 0.3-2.9 s of every cold start). Migrations only add, so the running old code is unaffected;
  if one is forgotten, the new code fails where it needs it and the nightly deadline check reports `database migrations not run yet` (GitHub emails).

## Cloud Run service config (if you change it in the console, come back and update this table)

| Item | Value |
|---|---|
| Project / region / service | `default-allen` / `us-east1` / `api-quant-lab`, URL `https://api-quant-lab-703253475033.us-east1.run.app` |
| Authentication | Allow unauthenticated invocations (the app does its own auth) |
| CPU / memory | 2 / 8 GiB |
| Request timeout | 3600 seconds (`/tasks/daily` is synchronous; the default 300 seconds would cut it off midway) |
| Execution environment / billing / min instances | Default (Cloud Run picks; second generation was only needed to mount the bucket, which stopped on 11-22; first generation measured no faster on 11-27) / request-based / 0 |
| Volumes | None. The data directory is on the instance's local disk (uses memory), and only files that are used get downloaded: about 1 GB a day for the pipeline |

Environment variables (names exactly as written; descriptions in `.env.example`):

| Name | Value |
|---|---|
| `QCLAB_DATABASE_URL` | The Neon connection string; **the role must be `qclab_writer`** (the pipeline writes `job_runs`, `data_checks`…). The service does not migrate at startup (see the release steps above) |
| `QCLAB_API_TOKEN` | The master token: Cloud Scheduler (`/tasks`, in the jobs' header), `/files`, and the dashboard (`/api`, the "master token" entry under the sign-in form, stored in the browser). Changing it means updating Cloud Run, the local `.env.prod`, the scheduler jobs (rerun `scripts/scheduler.sh`), and entering it again in the console (and the website, if it still reads `/files` with it rather than `QCLAB_READ_TOKEN`) |
| `QCLAB_NEON_AUTH_URL` | quant-lab's own Neon Auth (see "Accounts" below): `https://ep-winter-waterfall-b7mk4e0o.neonauth.c-13.us-east-1.aws.neon.tech/qclab/auth`. Not set = the dashboard accepts only the master token. Until 2026-11-28 it was sweetvaluelab's shared one (`https://ep-wandering-water-aqttp7tz.neonauth.c-8.us-east-1.aws.neon.tech/neondb/auth`) |
| `QCLAB_ADMIN_EMAILS` | Emails that are admin on their first sign-in, comma-separated (the owner's). Everyone else joins as a member: can see everything, can't write. Later changes happen on the dashboard's Users page |
| ~~`QCLAB_INVITE_CODE`~~ | Gone since 2026-11-28 (anyone with a verified email may sign up). Delete it from the service; left there it is ignored |
| `QCLAB_READ_TOKEN` | Read-only token: can only call `/files` (download data); given to teammates. Not set = `/files` accepts only `QCLAB_API_TOKEN`. After changing it, send it to teammates again |
| `FMP_API_KEY` | One key shared with the sweetvaluelab website |
| `QUANTLAB_DATA` / `QUANTLAB_DATA_ORIGIN` | `/tmp/quantlab-data` / `gs://quantlab-data-703253475033` |
| `QUANTLAB_FMP_RATE` | `600` (the plan's limit is 750 per minute; leave headroom) |

## Accounts (Neon Auth, Google, Resend)

Since 2026-11-28 quant-lab has its own accounts, separate from sweetvaluelab.com: Neon Auth (managed Better Auth) on the Neon project qclab,
branch main, database qclab. Sign-in: Google, or email + password (verification link at sign-up, reset link for a forgotten password).
Neon Auth sends those emails through Resend's SMTP. Who may enter and with which role is ours (`lab_members`, `quantlab/api/identity.py`):
any account with a verified email joins as a member on its first visit; admins change roles and disable accounts on `/dashboard/users`.
An account from the old shared Neon Auth keeps its row, role and disabled flag when the same email signs in again (the row moves to the new id).

Address: `https://ep-winter-waterfall-b7mk4e0o.neonauth.c-13.us-east-1.aws.neon.tech/qclab/auth` (in `web/src/lib/auth.ts`, `web/.env.production` and Cloud Run's `QCLAB_NEON_AUTH_URL`).

Set up once by the owner, in this order (the release waits for steps 1-6):

1. Done 2026-11-28 (`neon deploy` with a `neon.ts` holding `auth: true`): Neon Auth (Better Auth) on project qclab (`rough-mouse-16052385`),
   branch main, database `qclab`. Still to do in the Neon console: Settings → application name `quant-lab`.
2. Done 2026-11-28: trusted domain `https://lab.sweetvaluelab.com`; localhost is allowed for local work.
3. Google Cloud console → APIs & Services → Credentials → a new OAuth client (Web application) for quant-lab, with the redirect URI Neon Auth's
   Google provider page shows; put its client id and secret into that page.
4. Email & password: enabled, require email verification, method **link**, send verification on sign-up, revoke sessions on password reset.
5. Email provider → custom SMTP with Resend: verify the sending domain in Resend first, then host `smtp.resend.com`, port `465`, username `resend`,
   password = a Resend API key (sending only), sender `noreply@<that domain>`, name `quant-lab`. Send the test email from the Neon console.
6. Cloud Run: set `QCLAB_NEON_AUTH_URL` to the address above, delete `QCLAB_INVITE_CODE`. (The pages already carry the address.)

Until steps 4-5 are done an email sign-up gets no verification email (Neon's default sends none), so the backend keeps it out with
"verify your email"; Google accounts are verified and get in. Google works before step 3 too, on Neon's shared Google credentials (Google's screen then names Neon, not quant-lab).

Checking after release: sign up with an email address (the link arrives, opens the dashboard), sign out, "Forgot password?" (the link arrives, the new password works),
Continue with Google, and on `/dashboard/users` the owner's account shows as admin.

## Schedule (Cloud Scheduler, `scripts/scheduler.sh`)

Since 2026-11-27 (GitHub Actions ran out of minutes and stopped starting the jobs). Crons and time zone: `quantlab/jobs/schedule.py`, their only copy.

- `quantlab-daily`: US Eastern weekdays 17:00-22:30, every 30 minutes, `POST /tasks/daily/start`. It returns 202 within about 10 s; the run itself is a second request
  the service sends to its own `/tasks/daily`, which keeps CPU while in flight, up to the 3600 s request timeout (`quantlab/jobs/start.py`: Cloud Scheduler waits at most
  30 minutes, the pipeline takes about 40). The pipeline: update data → checks → suspects → features → coverage → one result file per live strategy
  (`results/<strategy>/<grading day>.json`, `quantlab/outputs.py`). Finished steps are skipped and a second run finds the lock taken ("busy"), so extra calls are harmless;
  when FMP is not complete it returns waiting and the next slot tries again. A strategy that fails makes the run "failed" (one `job_runs` record per try, product = strategy id) and is retried by the next call.
- `quantlab-watchdog`: 21:30 US Eastern on weekdays, `POST /tasks/watchdog`: if a live strategy (`"live": true` in `strategies/<ID>/config.json`) has no result file
  for the next trading day, it fires a `deadline` alert.
- **Alert emails** (Cloud Monitoring, also made by the script): "quant-lab: pipeline alert" on any `QUANTLAB_ALERT` log line (`deadline`, `data_check_failed`),
  and "quant-lab: scheduled call failed" when a scheduler attempt fails or a `/tasks/` request returns 5xx.
- The jobs carry the master token in their Authorization header: after changing `QCLAB_API_TOKEN`, run `QUANTLAB_ENV_FILE=.env.prod ./scripts/scheduler.sh <email>` again.
- Pause / resume / run now: `gcloud scheduler jobs pause|resume|run quantlab-daily --location us-east1 --project default-allen`.
- Manual runs and backfills: `QUANTLAB_ENV_FILE=.env.prod uv run ql job start daily --as-of <grading day>` (or `ql job start watchdog`); follow it on the dashboard's Daily runs page.
- One pipeline run takes about 40 minutes, mostly data: prices and market caps each call FMP once per security (about 5,000).
- The old Cloud Scheduler jobs `qclab-*` in the project call the retired `api-qc-lab` service; they are not part of this.

## When something breaks

| Symptom | What to do |
|---|---|
| Deadline check failed (a live strategy has no result file in time) | The problem line says the last run of that strategy or the upstream step it is stuck on. If FMP is incomplete, wait; otherwise fix it, merge into `main`, then run it by hand (`ql job start daily --as-of <day>`) |
| `data_check_failed` | The data was not committed and no result files are written. The "Data is blocked" card at the top of the console overview (CLI `ql data blocked`) says which check is stuck, which security, how to unblock it, and which days need a manual backfill and in what order; splits that don't match are judged under Data → Review. Results are in the `data_checks` table in the database. If an error is found only after the data was committed: `POST /tasks/rollback?version=<version>` |
| The service did not return normally | Check the Cloud Run logs |
| Need to pull the code of a release | Console → Revisions → Manage traffic, switch back to the previous one |

- `code_version` in run records: in the cloud it records the Cloud Run revision name (console builds don't write the commit hash into the image).
- The connection holding the pipeline lock sends `select 1` every 60 seconds (Neon kills transactions idle for 5 minutes).

## Not done yet

- The console doesn't start tasks: reruns and backfills are started by the owner with `ql job start daily --as-of <day>`, backtests locally with `ql backtest`
  (registered in the database and uploaded to the bucket when done, visible in the console). When a console button is really needed: an admin-only endpoint calling `/tasks/daily/start`.
