---
paths:
  - "qf/api/**"
  - "web/**"
---

# The local web: `qf/api` (FastAPI) + `web/` (Vite + React)

Design: issue #84 (pages, stages, what the web may and may not do). Decided 2026-10-26: **local only** — no cloud deploy, no login, listens on `127.0.0.1` only. Do not add auth, CORS for other origins, or a `0.0.0.0` bind.

```bash
pnpm web    # = .venv/bin/python -m qf web: http://127.0.0.1:8000, api + built pages; rebuilds web/dist/ first when stale
pnpm dev    # = .venv/bin/python -m qf web --dev: the api with reload and `pnpm --dir web dev` (:5173, /api proxied), one Ctrl-C
```

`qf/api/frontend.py` decides "stale" (anything in `SOURCES` newer than `web/dist/index.html`) and runs pnpm; the root `package.json` holds only those two scripts. `--no-build` serves `web/dist/` as it is. Building by hand still works:

```bash
pnpm --dir web install && pnpm --dir web build
```

`.claude/launch.json` has the `qf-web` preview config (port 8000; `qf web` builds `web/dist/` first when it is stale).

## Principles

1. **The logic exists once, in `qf`.** The api only turns qf's results into JSON and, for a button, calls a function qf already has. No backtest, study, analytics or formula is rewritten in the api or the frontend. If a page needs a number qf does not compute, add it to qf (with a test) and serve it.
2. **Anything the web can do, the CLI can do.** A backtest started from the page is `qf backtest` (same `runs/`, same registry version); a study is `qf study`; a cap or price verdict written from the page is the same CSV row a human writes (`caps.add`, `spikes.add`). The job page shows the equivalent command line.
3. **Read-mostly; the few writes are visible.** The writes: start a backtest / study (→ `runs/`, `registry/`), write a market-cap verdict (→ `qf/data/cap_reviews.csv`) or a daily-price verdict (→ `qf/data/price_reviews.csv`), both reviewed by Allen in `git diff`, and the IBKR 模拟盘 buttons (`qf/api/ibkr_paper.py`: run the day's decision, which fetches the sessions since the store from FMP into memory; send the orders, only if every check in `qf/live/daily.py` passes; sync fills - all into `data/ib/`, the same functions as `qf ibkr-paper …`). The web **never** runs `qf data update`, changes the store, or runs `shadow run / mark` (the shadow ledger is reviewed and committed by hand).
4. Not doing (section 8): editing strategy code in the browser, multi-user, permissions.

## `qf/api`

- `app.py`: `create_app(data=None, web_dist=..., runs_root=..., ledger_root=..., ib_root=..., ib_connect=...)` — one FastAPI app, every router under `/api`, the built `web/dist/` served for every other path (client-side routes). Tests pass a toy `Data` and temp folders.
- **One file per page** (`status`, `strategies`, `runs`, `backtests`, `factors`, `jobs`, `companies`, `quality`, `shadow`, `ibkr_paper`), each with its own `router = APIRouter()`; register a new one in `create_app`'s router tuple.
- **One shared `Data`** (`app.state.data`, `engine=True`) for every request and job, loaded lazily and kept in memory. Restart `qf web` after `qf data update`.
- **Long tasks** (`jobs.py`): one background thread, one job at a time (two would hold the data twice); the page polls every second (`usePoll`). Jobs live in memory; their results live in `runs/` / `registry/`.
- **Refuse rather than run stale**: a job or a verdict write is refused when `qf/` code changed since start (`code_stamp`), the store version changed, or `cap_reviews.csv` / `price_reviews.csv` was edited by hand — the registered code / data version would otherwise lie. Keep these checks when adding a write.
- Strategies are re-imported from `strategies/` before each launch, so editing a strategy file needs no restart.
- Dates from the page are validated as `YYYY-MM-DD` text exactly as typed on the CLI, because a registry version hashes the text.

### JSON conventions (section 5)

- Paths start with `/api/`; GET to read, POST only for the writes above.
- Plain JSON: numbers are numbers, **returns are decimals** (0.012 = 1.2%), dates `YYYY-MM-DD`, months `YYYY-MM`, missing = `null` (never NaN / Infinity).
- **Time series as columns** (`{"month": [...], "value": [...]}`), not a list of row objects.
- Errors: an HTTP status with FastAPI's `{"detail": "..."}`.
- Convert pandas through `jsonify.py` (`value`, `columns`, …) rather than hand-rolled `float()` / `str()`.

## `web/`

- Vite + React 19 + TypeScript + React Router 6; charts with recharts. pnpm (`web/pnpm-lock.yaml` in git; `web/node_modules/`, `web/dist/` are not). `pnpm --dir web build` runs `tsc --noEmit` then `vite build` — it must pass before pushing (the release CI runs it).
- `src/api.ts`: every `/api` call and the TypeScript type of what it returns, matching `qf/api/*.py`. Change both sides together.
- `src/pages/`: one file per page; `App.tsx`'s `NAV` is the sidebar - groups (交易 / 研究 / 数据) and their pages, as in the web design (#84) section 6. Routes are added in `App.tsx`; a renamed page keeps its old path as a redirect (`Moved`).
- Data fetching: `lib/use-api.ts` (`useApi`, `useReloadable` after a write), `lib/use-poll.ts` (jobs). Formatting: `lib/format.ts`.
- `@/` is the alias for `src/`.
- UI text is **Chinese** (labels, headings, explanations); identifiers and comments are English.

### Design system: SweetValueLab's "Terminal", vendored

- `src/design/terminal.css` and `src/design/ui.tsx` are **copied from quant-trading** (the header names the commit). **Do not edit them here** — change them in quant-trading and copy again.
- Light only: cool white background, one blue interaction colour, green / orange-red semantic colours, amber for stale / pending, everything else grey. Headings Bricolage Grotesque, body Geist, **every number, code and date in JetBrains Mono** (`className="num"`).
- Build pages from the atoms in `ui.tsx` (`Panel`, `PanelHead`, `KpiStrip`, `Pill`, `Th` / `Td`, …).
- This site's own styles go only in `src/lab.css`, with the **`.lab-` prefix**, using the CSS variables — **never a literal colour value**.
- Charts are SVG and cannot read CSS variables, so chart colours come from `src/lib/colors.ts` (hex values mirroring the `:root` tokens; keep in step).
