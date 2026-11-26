---
paths:
  - "web/**"
  - "quantlab/api/internal/**"
  - "tests/web/**"
---

# Console UI: `web/` (Vite + React) and the internal API `quantlab/api/internal/`

For the list of endpoints see `quantlab/api/internal/__init__.py` and the docstring at the top of each module.

## Page structure: two levels, by trading strategy (Allen 2026-11-22)

```
/                      Overview: list of strategies and today's status
/s/<strategy>/…        One strategy: overview, grades (incl. tickers), scores, research, backtests (incl. algorithms), runs
/data  /factors  /daily   Shared by all strategies: data, factor library, daily runs (the whole pipeline)
```

- The "Strategies" group on the left: first the grade products (the backend registry `quantlab/sweetvaluelab/products.py`, `GET /api/products`), then the strategies anyone
  registered with `ql new` (`strategy_registry` in the database, `GET /api/team/strategies`, page `/strategy/<name>`).
- The list of grade products is in the backend registry `quantlab/sweetvaluelab/products.py` (`GET /api/products`). **Adding a strategy changes only the registry**; the nav and pages gain an entry by themselves;
  the frontend never hard-codes `grades` or `grades_short`.
- Pages inside a strategy use `lib/product.ts`: `useProductKey()` gets the current strategy, `useBase()` builds in-site links (`${base}/grades`), and API calls carry `product`.
  The frame and tabs are in `components/StrategyLayout.tsx`, the routes in `routes.tsx` (old URLs redirect there).
- Files under `strategies/` written the QuantConnect way are called "**algorithms**" in the UI; "strategy" means a product.
- For anything new, first decide whether it belongs to one strategy or is shared, then decide where it goes.

## UI uses only the Terminal design system

- `web/src/design/` is copied verbatim from quant-trading (sweetvaluelab's Terminal). **Don't change this directory**;
  to change it, change it in quant-trading and copy it over again.
- Look for new things in this order:
  1. `design/ui.tsx`: `Panel`, `PanelHead`, `Kpi`, `KpiStrip`, `StatTile`, `Chip`, `Segmented`, `Pill`, `Bar`, `Th`, `Td`, `Row`, `Stack`, `Grid`, `Facts`, `Empty`…
  2. `design/public-chrome.tsx`: `PageSection` (the page frame), `PageHead`, `EntityHead`, `TabStrip`, `Breadcrumbs`
  3. `components/console.tsx`: the console's own composites, `DataTable`, `Button`, `ConfirmDialog`, `Load`, `ErrorBox`, `RunStatus`, `useToast`…
  4. None of these: build it from Terminal's tokens (`var(--…)`) and the atoms above, and put it in `components/`.
- `web/src/design-system.test.ts` checks (outside `design/`): light theme only; no hex colours; no hand-written centred containers (use `PageSection`);
  no `clamp()`; no token definitions; widths only via `--w-page`, `--w-measure`. If explanatory text needs to mention something like `#123`, put it in a comment.
- Tiers use `GradeBadge`, statuses use `Pill` (tone: up / down / accent / warn / muted). Numbers, code and dates get `className="num"` (monospace).
- UI text is all English (2026-11-26); dates are always `YYYY-MM-DD`. Desktop first, readable on narrow screens (tables scroll horizontally).

## Internal API

- **The console reads only Neon, never the big tables in the data directory** (Allen 2026-11-25): prices `prices_daily`, market cap `market_cap`, the factor table `features`,
  statements `statements`. A cold instance touching one of these tables for the first time downloads every year's file from the bucket (hundreds of MB), and the page waits tens of seconds.
  Numbers computed from these tables are computed by the daily pipeline and stored in Neon, and the API reads them directly; only when the database doesn't have them (earlier days, or the data changed) are they computed once and stored back.
  Stored today: `data_flags` (suspect values on the review page), `company_snapshots` (company info next to the grades table), `factor_coverage` (factor coverage),
  `version_scores` (version scores).
  `tests/web/test_no_heavy_reads.py` checks this; the only exception is the detail of one security (`/api/data/window`, `/api/data/securities/…`).
- One module per page (`overview.py`, `grades.py`…), each with `build(connect, settings, p)`, registered in `MODULES` in `__init__.py`.
- Other modules (grade queries, versions and scores, data review, experiment registry) are imported directly by the API files. `Providers` in `providers.py` holds only the few things tests and local development need to swap (data directory, "now", run directory, algorithm directory).
  When something needed doesn't exist yet (e.g. the data directory hasn't been built), raise `Unavailable` (503).
- Who can call (`quantlab/api/identity.py`, 2026-11-25): the master token `QCLAB_API_TOKEN` (machines and emergencies), or a Neon Auth JWT
  (accounts shared with sweetvaluelab, Google sign-in) from a lab member (`lab_members`, who joined by entering the invite code the first time).
  **Endpoints that change data add `dependencies=[Depends(require_admin)]`**, and record "who changed it" with `data.by(request)` (the email of the signed-in person).
  Locally, with neither the master token nor Neon Auth configured, nothing is checked.
  Frontend: `lib/auth.ts` (asks Neon for the JWT; on return from Google sign-in, first exchanges `neon_auth_session_verifier` from the address bar for a session), `pages/Login.tsx`
  (Google sign-in → enter the invite code; the master-token entry is tucked below). `api/client.ts` sends the master token if it has one stored, otherwise the JWT.
- The API only turns the results of existing functions into JSON. Algorithms and definitions are not rewritten in the API or the frontend: if a number is missing, add it in the right module (with tests).

## When an endpoint's response changes

One sample per endpoint governs its shape for both backend and frontend (`tests/web/shapes/`):

```bash
UPDATE_SHAPES=1 uv run pytest tests/web/test_shapes.py   # rewrite the samples
pnpm --dir web typecheck                                           # see whether web/src/api/types.ts needs to follow
```

## Running it and checking

```bash
./scripts/dev.sh            # API 8010 + frontend 5173 (page at http://localhost:5173/console/), reloads on code changes
pnpm --dir web test         # vitest, including design-system.test.ts
pnpm --dir web build        # tsc + build, output written to quantlab/api/internal/static/
pnpm --dir web build:cf     # the Cloudflare build (dist/console/); the production pages run on a Worker, see .claude/rules/deploy.md
```

When a page is done, walk through its main actions in a browser and take screenshots; attach them to the PR.
