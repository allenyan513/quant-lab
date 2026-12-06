---
paths:
  - "web/**"
  - "quantlab/api/internal/**"
  - "tests/web/**"
---

# Web pages: `web/` (Vite + React) and the internal API `quantlab/api/internal/`

For the list of endpoints see `quantlab/api/internal/__init__.py` and the docstring at the top of each module.

## Page structure: the public site, and the dashboard under /dashboard

One build, two apps (`src/main.tsx` picks by the address; links between them are plain `<a href>`):

```
/  /login  /signup  /forgot-password  /reset-password        the public site (src/site/): homepage, sign-in pages. Static: no API data
/docs/...                                                   the docs (src/docs/, 2026-12-02): docs/*.md rendered with Terminal's tokens, Mermaid
                                                            figures, public, no API data. Canvas: https://claude.ai/artifact/GxkC1XEcNigqZHanTigDcL
/dashboard/...                                              the dashboard (src/App.tsx, src/routes.tsx; was /console until 2026-11-28)
```

Inside the dashboard, one level, everything global (paths relative to /dashboard):

```
/                           Overview (2026-12-01): Needs you, every strategy (today's result file, latest backtest), data tiles;
                            one request, GET /api/overview (the latest runs, day by day, are on Pipeline › Records)
/strategy/<name>[/backtests|/paper-trade|/live-trade|/outputs]   One strategy = one project (strategies/<name>/; 2026-12-01): Code (the
                            default, read only), Backtests, Paper trade (its paper account, 2026-12-02; canvas
                            https://claude.ai/artifact/41jkovENmDPoJAmYEXeTdL), Live trade (not built yet), Outputs (daily result files;
                            ?day=<date> picks a day; /results redirects). Only breadcrumbs + tabs on top; the tab fills the window
/strategy/<name>/backtests/<runId>             One backtest under its strategy: progress while it runs, then KPIs, Overview / Positions / Insights (only if it emitted any) / Orders / Log / Code
/backtests/<runId>          The old address of one backtest, still shows it (comparing = ticking runs on a strategy's Backtests tab)
/new-strategy               "+ New strategy" in the left nav: how a strategy reaches the site (git, `ql new`)
/data/*  /features           The sidebar's Data group: data (tabs: datasets, versions, checks, review, security), the feature
                            library (a computed input and its values in the features table; /factors and /research redirect)
/studies[/<runId>]          Every study; not in the sidebar, reached from Features ("All studies", each feature's latest study)
/pipeline[/records[/<runId>]]   System > Pipeline (2026-12-03; canvas https://claude.ai/artifact/69B8B8rep2pwbxLo1LN6xq): Tonight (one night's
                            scheduled calls from task_calls against quantlab/jobs/schedule.py, its five steps, the watchdog; ?night=) and Records
                            (every run record; /daily[/<runId>] redirects here). One request, GET /api/pipeline
/users                                                  System > Users: accounts and roles (only shown with the users permission)
/account                                                Profile, password, sessions, role (in the user menu)
```

- The "Strategies" group on the left lists `GET /api/team/strategies`: the folders in this site's own `strategies/` (Allen 2026-11-29;
  `quantlab/engine/registry.py`): a laptop's site shows its working copy, the online site main's. The folder name is the strategy's name
  (no display title since 2026-12-01); author, description and outputs / paper_trade / live_trade come from each `config.json`, read only
  through `quantlab/engine/strategy_config.py`; nothing is registered in the database. A strategy's backtests (experiments, by name) show wherever its folder is, flagged
  "Other code" when their code fingerprint (`summary.code`) differs from the site's folder. The frontend never hard-codes strategy names.
- A strategy's daily outputs come from its result files (`quantlab/live/outputs.py`): `GET /api/team/strategies/<name>/results` (the index)
  and `.../results/<date>` (one file, exactly as written). Grading into tiers is not the console's business.
- A strategy, a project and an algorithm are one thing (Allen, 2026-11-28): every backtest hangs under its strategy. The strategy and backtest
  pages follow the approved design canvas block by block (strategy page: https://claude.ai/artifact/33NZcnhRoKQHHbYt5SVA2e, 2026-12-01; backtest
  page: https://claude.ai/artifact/9v4sqqhavZwnga1LmpMywU): change the canvas first, then the page. Exception (Allen 2026-12-02, compared by
  screenshot): a backtest's page and the Paper trade tab share one compact results layout that fills the window, the page itself never
  scrolling (`components/results.tsx`, console.css `.cx-results`): headline, tabs, two columns that scroll inside, equity with its drawdown in one panel. The old `/algorithms` and
  `/backtests` list pages are gone; `/algorithms/<name>` goes to the strategy's Code tab.
- **Backtests run on laptops only** (`ql backtest`; the site's Run backtest and the runner service were removed 2026-11-29), and for now stay there
  (`SHARE = False` in `quantlab/engine/backtest.py`, 2026-12-03: no new backtests reach the site). With it on, the run records
  itself, its progress and who ran it (git email) in `experiments`, and sends its run directory through `PUT /files/runs/<run_id>/…`
  (`quantlab/api/files.py`). A running backtest's page polls `GET /api/backtests/<runId>` every 5 seconds; `experiment.progress` drives the bar.

## Sign-in protection (2026-11-28)

- **The backend is the protection.** Every `/api` endpoint passes `identity.guard`: no credentials 401, not in the lab 403.
  `tests/web/test_identity.py::test_every_api_endpoint_needs_credentials` calls every endpoint without credentials, so a new one without the guard fails there.
  Writes add `require_admin` (= `require("write")`), the Users endpoints `require("users")`; members write nothing through `/api`
  (`test_every_write_route_needs_admin`).
- **The dashboard shows nothing before "who am I".** `App.tsx` fetches `/api/lab/me` first; the frame, nav and page requests start only for a member.
  Signed out: `/login?next=<page>`. Not verified or disabled: `/login`, which says why. The Worker answers 401 to `/api` without a token before Cloud Run.
- **Pages ask for a permission, not a role**: `useCan("write")` / `useMe()` (`components/me.tsx`). Without it, hide the write action and show `<ReadOnlyNote />`.
- **Local development signs in for real**: the `.env` teammates get carries `QUANTLAB_NEON_AUTH_URL`, so `./scripts/dev.sh` asks for your account. On the member database
  account the member list is unreadable, so locally everyone is a read-only member (`managed: false`); with `~/.config/quantlab/prod.env` the roles are the real ones.
  Only tests and the fake-data server (`QUANTLAB_ENV_FILE=` with nothing configured) run open, and the dashboard then shows an "Open" banner.
- The sidebar holds only places to work: Today, Strategies, Data (Data, Features), System (Pipeline; Users with the users permission)
  (Allen 2026-12-01, System 2026-12-03). Who you are is the user menu
  pinned to the bottom of the sidebar (avatar and name; it opens upward): Account (`/dashboard/account`: name, sign-in method, password,
  sign out everywhere, role) and Sign out. The top bar keeps only the wordmark, the status dot and the data version
  (at phone width, where the sidebar is one scrolling row, the avatar moves to the top bar). The sidebar is exactly as tall as the window
  (`--page-top`/`--page-bottom` as `.cx-page-fill`): a short page must not scroll.

## UI uses only the Terminal design system

- `web/src/design/` is copied verbatim from quant-trading (sweetvaluelab's Terminal). **Don't change this directory**;
  to change it, change it in quant-trading and copy it over again.
- Look for new things in this order:
  1. `design/ui.tsx`: `Panel`, `PanelHead`, `Kpi`, `KpiStrip`, `StatTile`, `Chip`, `Segmented`, `Pill`, `Bar`, `Th`, `Td`, `Row`, `Stack`, `Grid`, `Facts`, `Empty`…
  2. `design/public-chrome.tsx`: `PageSection` (the page frame), `PageHead`, `EntityHead`, `TabStrip`, `Breadcrumbs`
  3. `components/console.tsx`: the console's own composites, `DataTable`, `Button`, `ConfirmDialog`, `Load`, `ErrorBox`, `RunStatus`, `useToast`…
     A run's results (headline KPIs, equity / drawdown / yearly charts, statistics, orders, log) are `components/results.tsx`, shared by a
     backtest and a paper account (2026-12-02): change them there, never copy them into a page.
  4. None of these: build it from Terminal's tokens (`var(--…)`) and the atoms above, and put it in `components/`.
- The public site (`src/site/`, styles in `site/site.css`) follows the same rules: Terminal's tokens and atoms, `PageSection` for every band.
- `web/src/design-system.test.ts` checks (outside `design/`): light theme only; no hex colours; no hand-written centred containers (use `PageSection`);
  no `clamp()`; no token definitions; widths only via `--w-page`, `--w-measure`. If explanatory text needs to mention something like `#123`, put it in a comment.
- Statuses use `Pill` (tone: up / down / accent / warn / muted). Numbers, code and dates get `className="num"` (monospace).
- Dates are always `YYYY-MM-DD`. Desktop first, readable on narrow screens (tables scroll horizontally).

## Internal API

- **The console reads only Neon, never the big tables in the data directory**: prices `prices_daily`, market cap `market_cap`, the features table `features`,
  statements `statements`. A cold instance touching one of these tables for the first time downloads every year's file from the bucket (hundreds of MB), and the page waits tens of seconds.
  Numbers computed from these tables are computed by the daily pipeline and stored in Neon, and the API reads them directly; only when the database doesn't have them (earlier days, or the data changed) are they computed once and stored back.
  Stored today: `data_flags` (suspect values on the review page), `feature_coverage` (feature coverage).
  The daily result files (`results/…`) are small JSON and are read directly (`quantlab/api/internal/results.py`).
  `tests/web/test_no_heavy_reads.py` checks this; the only exception is the detail of one security (`/api/data/window`, `/api/data/securities/…`).
- One module per page (`overview.py`, `team.py`…), each with `build(connect, settings, p)`, registered in `MODULES` in `__init__.py`.
- **No data libraries at module level** (pandas, numpy, pyarrow, duckdb, exchange_calendars, jwt; 2026-11-27, issue #268): the console is built at service startup, and
  importing them cost about 4.4 s of every cold Cloud Run start. Import them inside the function that really computes with them; plain lists the console shows
  come from small files or Neon (`data/nyse_calendar.json`, `features/catalog.json`). `tests/web/test_modules.py` checks startup and each endpoint's first request
  against `tests/perf_budget.json`; an endpoint that really reads big tables goes in its `may_load_heavy` with a reason.
  `tests/test_console_light.py` checks the module-level imports from the code alone (no database needed, every `check.sh`).
- **Budget per endpoint** (`tests/web/test_endpoint_budget.py`, `tests/perf_budget.json` "endpoints"): the first request to each GET endpoint runs at most
  `sql` statements, allocates at most `mb`, and asks the bucket for nothing unless `may_download` names it with a reason. A new endpoint is added to
  `endpoints()` in `tests/web/test_shapes.py`, then `UPDATE_BUDGET=1 uv run pytest tests/web/test_endpoint_budget.py` records its budget; a raised one needs its reason in the PR.
- Other modules (data review, experiment registry, strategy registry, daily results) are imported directly by the API files. `Providers` in `providers.py` holds only the few things tests and local development need to swap (data directory, "now", run directory, algorithm directory).
  When something needed doesn't exist yet (e.g. the data directory hasn't been built), raise `Unavailable` (503).
- Who can call (`quantlab/api/identity.py`): the master token `QUANTLAB_API_TOKEN` (machines and emergencies), or a JWT from QuantLab's own Neon Auth
  (Google, or email + password; 2026-11-28) with a verified email. The first visit adds the account to `lab_members` with the default role.
  **Roles are permission sets** (`ROLES`: member = read; admin = read, write, users). Endpoints ask for a permission, never a role name:
  **endpoints that change data add `dependencies=[Depends(require_admin)]`** (= `require("write")`), and record "who changed it" with `data.by(request)`.
  The frontend checks `me.permissions`, not `me.role`. A new role is one line in `ROLES` plus a migration widening the check on `lab_members.role`.
  Locally, with neither the master token nor Neon Auth configured, nothing is checked.
  Frontend: `lib/auth.ts` (the Neon Auth calls; asks Neon for the JWT; on return from Google sign-in, first exchanges `neon_auth_session_verifier` from the address bar for a session),
  `site/Auth.tsx` (sign in, sign up, the 6-digit email code, forgot and reset password; the master-token entry is tucked under sign-in). `api/client.ts` sends the master token if it has one stored, otherwise the JWT.
- The API only turns the results of existing functions into JSON. Algorithms and definitions are not rewritten in the API or the frontend: if a number is missing, add it in the right module (with tests).

## When an endpoint's response changes

One sample per endpoint governs its shape for both backend and frontend (`tests/web/shapes/`):

```bash
UPDATE_SHAPES=1 uv run pytest tests/web/test_shapes.py   # rewrite the samples
pnpm --dir web typecheck                                           # see whether web/src/api/types.ts needs to follow
```

## Running it and checking

```bash
./scripts/dev.sh            # API 8010 + frontend 5173 (homepage http://localhost:5173/, dashboard /dashboard/), reloads on code changes
pnpm --dir web test         # vitest, including design-system.test.ts
pnpm --dir web build        # tsc + build, output written to quantlab/api/internal/static/
pnpm --dir web build:cf     # the Cloudflare build (dist/); the production pages run on a Worker, see .claude/rules/deploy.md
```

When a page is done, walk through its main actions in a browser and take screenshots; attach them to the PR.
