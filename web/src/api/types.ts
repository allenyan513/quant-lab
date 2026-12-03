/** Types of API return values.
 * Dates are YYYY-MM-DD strings; timestamps are ISO strings with a time zone. Backend samples live in tests/web/shapes/,
 * and src/api/shapes.check.ts makes tsc check that the samples match the types here. */

export type Num = number | null;
export type Grade = "S" | "A" | "B" | "C" | "D";

// -- Overview (GET /api/overview, quantlab/api/internal/overview.py; 2026-12-01: needs you, strategies, data in one request) --
export type NeedsYou = { level: "block" | "warn" | "info"; kind: string; label: string; text: string; link: string };
export type OutputsState = "written" | "failed" | "running" | "waiting" | "off";
export type OverviewStrategy = {
  name: string;
  /** today's result file (results/<name>/<as_of>.json); state off = outputs not enabled in config.json */
  outputs: { enabled: boolean; state: OutputsState; at: string | null; error_kind: string | null };
  latest_backtest: { run_id: string; status: string; started_at: string; by: string | null; net: string | null; sharpe: string | null } | null;
  backtests: number;
  config_error: string | null;
};
export type Overview = {
  as_of: string;
  now: string;
  needs_you: NeedsYou[];
  strategies: OverviewStrategy[];
  data: {
    version: string | null;
    updated_through: string | null;
    /** trading days the data lags the grading day: 0 = up to date */
    behind: number | null;
    update: { as_of: string; status: string; error_kind: string | null; attempt: number | null; finished_at: string | null } | null;
    checks: { day: string | null; total: number; passed: number; warned: number; blocked: number };
    coverage: { day: string; priced: number; previous: number } | null;
    /** stocks left out of every read because a per-stock check failed (quantlab/data/quarantine.py) */
    quarantined: number;
    issues: { open: number; by_kind: Record<string, number> };
  };
};

// -- Daily results (quantlab/live/outputs.py, format 1) --
export type ResultIndex = { strategy: string; version: string | null; latest: string | null; days: string[] };
export type ResultFile = {
  format: number;
  strategy: string;
  version: string | null;
  as_of: string;
  data_through: string | null;
  horizon: string;
  generated_at: string;
  code_version: string | null;
  data_version: string | null;
  params: Record<string, string>;
  insights: InsightRow[];
};

// -- Paper trading (quantlab/live/paper.py, format 1) --
export type PaperSegment = {
  n: number;
  start: string;
  end: string | null;
  from: string | null;
  code: string;
  params: Record<string, string>;
  commit: string | null;
};
export type PaperAccount = {
  id: string;
  start: string;
  end: string | null;
  status: "running" | "ended";
  cash: number | null;
  reason: string | null;
  segments: PaperSegment[];
};
export type PaperDayRow = {
  day: string;
  segment: number;
  cash: number;
  equity: number;
  benchmark: number | null;
  fills: number;
  fees: number;
  dividends: number;
  traded?: number;
  log?: number;
  drift: boolean;
};
export type PaperPosition = { symbol: string; sid: number; quantity: number; avg_price: number; price: number | null; value: number | null; weight: number | null; since: string | null };
/** Holdings at one day's close: a paper day, or a backtest's last day (GET /api/backtests/<id>/positions; day null when the run has none). */
export type Holdings = { day: string | null; cash: number | null; equity: number | null; positions: PaperPosition[] };
export type PaperFill = { order_id: number; symbol: string; sid: number; quantity: number; price: number; fee: number; tag: string };
export type PaperOrder = { order_id: number; symbol: string; sid: number; quantity: number; tag: string; placed: string; status: string };
export type PaperDay = {
  format: number;
  strategy: string;
  account: string;
  segment: number;
  day: string;
  cash: number;
  holdings: number;
  equity: number;
  benchmark: number | null;
  dividends: number;
  positions: PaperPosition[];
  fills: PaperFill[];
  orders_next: PaperOrder[];
  log: string[];
  code: string;
  engine: string;
  commit: string | null;
  data_version: string | null;
  generated_at: string;
  backfilled: boolean;
  drift: { first_day: string; stored_equity: number; replay_equity: number } | null;
};
export type Paper = {
  strategy: string;
  enabled: boolean | null;
  accounts: PaperAccount[];
  account: string | null;
  days: PaperDayRow[];
  latest: PaperDay | null;
  next_open: string | null;
  totals: { trading_days?: number; fills?: number; fees?: number; dividends?: number; traded?: number };
  statistics: Record<string, string>;
  charts: Charts["charts"];
  short_history: boolean;
  nights: Run[];
};

// -- Jobs --
/** A run record (core.runs). product: the pipeline step ("data", "features", or the results step of a live strategy). */
export type Run = {
  run_id: string;
  product: string;
  as_of: string;
  model_version: string;
  role: string;
  status: string;
  attempt: number;
  execution: string | null;
  started_at: string;
  finished_at: string | null;
  error_kind: string | null;
  error: string | null;
  data_through: string | null;
  code_version: string | null;
  data_version: string | null;
};
export type Runs = { runs: Run[]; models?: string[]; next_before: string | null };

/** One call to a scheduled task (task_calls). state is what it did, in the timeline's words:
 * daily ran | nothing | busy | waiting | running | failed; watchdog ok | problems | running | failed. */
export type TaskCall = {
  call_id: string;
  task: "daily" | "watchdog" | string;
  source: "scheduler" | "manual" | string;
  called_at: string;
  finished_at: string | null;
  as_of: string | null;
  http_status: number | null;
  raw_state: string;
  state: string;
  steps: { name: string; state: string; detail: string; seconds: number }[];
  problems: string[] | null;
  error: string | null;
  seconds?: number;
};
/** An expected call (from quantlab/jobs/schedule.py) and the call that came, if one did. state adds upcoming | missed | unrecorded. */
export type Tick = { job: string; task: string; at: string; state: string; call: TaskCall | null };
export type PipelineJob = {
  name: string;
  task: string;
  path: string;
  about: string;
  when: string;
  cron: string;
  per_night: number;
  next: string;
  last: TaskCall | null;
  nights: { night: string; state: string }[];
};
export type PipelineStep = {
  key: "data" | "checks" | "features" | "results" | "paper" | string;
  status: string;
  span: { from: string | null; to: string | null };
  attempts: number;
  done: number;
  of: number;
  items: { id: string; status: string; finished_at: string | null; error: string | null }[];
  error: string | null;
};
export type NightRun = Pick<Run, "run_id" | "product" | "as_of" | "model_version" | "status" | "attempt" | "started_at" | "finished_at" | "error_kind" | "error">;
/** GET /api/pipeline?night= (System > Pipeline, Tonight). */
export type Pipeline = {
  now: string;
  tonight: string;
  records: number;
  jobs: PipelineJob[];
  night: { day: string; grading_day: string; data_day: string; prev: string; next: string | null };
  ticks: Tick[];
  others: TaskCall[];
  runs: NightRun[];
  steps: PipelineStep[];
  watchdog: TaskCall | null;
  strategies: string[];
  paper: string[];
};

// -- Backtests and research --
export type Summary = {
  main: Num;
  main_t: Num;
  main_2008_2020: Num;
  main_2021: Num;
  s_d: Num;
  s_d_t: Num;
  ex_s_t: Num;
  changed: Num;
  coverage: Num;
  passed: boolean;
  checks: Record<string, boolean>;
};
export type Experiment = {
  run_id: string;
  kind: "backtest" | "study" | "live";
  name: string;
  params: Record<string, unknown>;
  code_version: string;
  data_version: string | null;
  place: string;
  status: "queued" | "running" | "completed" | "failed";
  execution: string | null;
  summary: Partial<Summary> | null;
  error: string | null;
  started_at: string;
  finished_at: string | null;
  /** git email of whoever ran ql backtest run */
  requested_by: string | null;
  /** while the run is going: how far the algorithm clock has got */
  progress: Progress | null;
};
export type Progress = { day: string; done: number; total: number };
export type RunJson = {
  run_id: string;
  kind: string;
  name: string;
  params: Record<string, unknown>;
  start: string | null;
  end: string | null;
  code_version: string;
  data_version: string | null;
  where: string;
  status: string;
  started_at: string;
  finished_at: string | null;
  statistics: Record<string, string>;
  error: string | null;
};
export type Monthly = { date: string; base: Num; S: Num; A: Num; B: Num; C: Num; D: Num; main: Num; s_d: Num; n: number; changed: Num };
export type Evaluation = {
  horizon: number;
  grid: string;
  summary: Summary;
  monthly: Monthly[];
  yearly: { year: number; main: Num; s_d: Num }[];
};
export type Backtests = { backtests: (Experiment & { start: string | null; end: string | null })[]; names: string[]; next_before: string | null };
export type Backtest = {
  run_id: string;
  run: RunJson | null;
  experiment: Experiment | null;
  trials: number | null;
  summary: Partial<Summary> | null;
  has_evaluation: boolean;
  has_log: boolean;
  insight_days: string[];
};
// One day's view recorded by the engine (insights/<date>.json in the run directory; quantlab/engine/results.py)
export type InsightRow = {
  symbol: string;
  sid: number | null;
  direction: "up" | "down" | "flat";
  period_days: number;
  magnitude: Num;
  confidence: Num;
  weight: Num;
  tag: string | null;
  source_model: string | null;
};
export type InsightDay = { as_of: string; data_through: string | null; insights: InsightRow[] };
export type Log = { total: number; lines: string[] };
export type Charts = { charts: Record<string, Record<string, [string, number | null][]>> };
export type Feature = {
  name: string;
  source: string;
  note: string;
  quarters: number;
  bars: number;
  coverage: Num;
  latest: { feature: string; run_id: string; status: string; summary: Partial<Summary> | null; started_at: string } | null;
};
export type Features = { on: string | null; features: Feature[] };
export type Studies = {
  studies: Experiment[];
  groups: { name: string; runs: number; trials: number; latest: string }[];
};
export type Study = { run_id: string; run: RunJson | null; evaluation: Evaluation | null; experiment: Experiment | null; trials: number | null };

// -- Data --
export type TableInfo = { name: string; layer: string; rows: number; min_date: string | null; max_date: string | null; files: number; changed_at: string | null };
export type Tables = { version: string; created_at: string | null; tables: TableInfo[] };
export type Versions = { versions: { version: string; created_at: string; note: string; parent: string | null; current: boolean }[] };
export type Check = { name: string; level: "block" | "warn"; ok: boolean; detail: string; checked_at: string; data_version: string | null };
export type Checks = { day: string | null; days: string[]; checks: Check[] };
/** One item blocking the update (currently only splits). verdict: null if not yet judged. */
export type BlockedItem = {
  kind: string; sid: number; symbol: string | null; day: string; ratio: number; close: number; prev_close: number; move: number;
  verdict: "real" | "wrong" | null;
  issues: { id: number; kind: string; sid: number; detail: Record<string, unknown>; created_at: string }[]; // open issues for the same security
};
/** fix: review = judge one by one on the review page; wait = wait for FMP, the next scheduled run retries; code = the code needs a fix. */
export type BlockedCheck = { name: string; detail: string; fix: "review" | "wait" | "code"; how: string; items: BlockedItem[] };
/** What to do once blocked. manual: days the schedule will not backfill and that need a manual run, already sorted in backfill order (latest first). */
export type Release = { next_run: string; next_as_of: string; missed: string[]; manual: string[]; manual_commands: string[] };
export type Blocked = {
  blocked: { day: string; attempts: number; first_failed_at: string; last_failed_at: string; checks: BlockedCheck[]; pending: number; release: Release } | null;
};
export type Suspect = { sid: number; symbol: string | null; date: string; value: Num; reason: string; last_date: string; days: number };
export type ReviewKind = "cap" | "price" | "split";
/** since: cap and price only look at this day onward (the console only scans the last year; use `ql admin data suspects --from` for older); null for split. */
export type Suspects = { kind: ReviewKind; since: string | null; suspects: Suspect[] };
/** A stock left out of every read (quantlab/data/quarantine.py): day = the problem day (the split date), since = the day it went
 * on the list, sessions = trading days on the list, verdict = a human's verdict on that split (null = not judged). */
export type QuarantinedStock = {
  sid: number;
  symbol: string | null;
  day: string;
  since: string;
  sessions: number;
  check_name: string;
  detail: string;
  ratio: number | null;
  verdict: "real" | "wrong" | null;
};
export type Quarantine = { version: string; quarantined: QuarantinedStock[] };
export type Window = { sid: number; symbol: string | null; first: string; last: string; series: { date: string; close: Num; market_cap?: Num; shares?: Num }[] };
export type Review = { kind: ReviewKind; sid: number; day: string; verdict: "real" | "wrong"; set_by: string; note: string; set_at: string; symbol?: string | null };
export type Reviews = { reviews: Review[] };
export type Issue = { id: number; kind: string; sid: number | null; detail: Record<string, unknown>; status: "open" | "resolved" | "ignored"; created_at: string; resolved_at: string | null; resolved_by: string | null; symbol: string | null };
export type Issues = { issues: Issue[] };
export type Security = {
  sid: number;
  symbol: string;
  security: Record<string, string | number | boolean | null>;
  symbols: { sid: number; start_date: string; end_date: string | null; symbol_fmp: string; symbol_pub: string; known_date: string }[];
  prices: { sid: number; date: string; open: Num; high: Num; low: Num; close: Num; volume: Num; adj_close: Num }[];
  splits: { sid: number; date: string; ratio: number; known_date: string }[];
  dividends: { sid: number; ex_date: string; amount: number; known_date: string }[];
  market_cap: { date: string; market_cap: Num; shares: Num }[];
  statements: (Record<string, string | number | boolean | null> & { period_end: string; version: number; latest: boolean; restated: boolean })[];
};

/** GET /api/lab/me: who am I (quantlab/api/identity.py). kind: local (no check on this machine) / machine (master token) / member (signed-in person).
 * A new account with a verified email joins the lab on this call. member=false: the email is not verified yet (email_verified false), or disabled.
 * permissions come from the role (identity.ROLES): read, write (change data), users (the Users page). Check a permission, not a role name. */
export interface LabMe {
  kind: string;
  member: boolean;
  disabled: boolean;
  email_verified: boolean;
  role: string | null;
  permissions: string[];
  /** false: this server's database account can't read the member list (local development), so the role is the default one */
  managed: boolean;
  joined_at: string | null;
  user_id: string | null;
  email: string | null;
  name: string | null;
}

/** One account in lab_members (GET /api/lab/users, PATCH /api/lab/users/<user_id>). */
export interface LabUser {
  user_id: string;
  email: string | null;
  name: string | null;
  role: string;
  disabled: boolean;
  joined_at: string;
  last_seen_at: string | null;
  /** who last changed the role or disabled flag (an admin's email, or "master token"), and when */
  updated_at: string | null;
  updated_by: string | null;
}

/** GET /api/lab/users: every account, and the roles with what each may do. */
export interface LabUsers {
  users: LabUser[];
  roles: { name: string; permissions: string[] }[];
}

/** A strategy: a folder strategies/<name>/ in this site's code (quantlab/engine/registry.py); the folder name is its name (no title since 2026-12-01).
 * Author (owner) and description come from its config.json, null when it has none; outputs = outputs.enabled; config_error = why the
 * config.json is refused (quantlab/engine/strategy_config.py), else null. */
export interface TeamStrategy {
  name: string;
  description: string;
  owner: string | null;
  owner_email: string | null;
  outputs: boolean;
  config_error: string | null;
}

/** The sections of config.json that say how the platform runs a strategy (quantlab/engine/strategy_config.py). */
export interface StrategyConfig {
  outputs: { enabled: boolean; schedule: string; format: number; horizon: string | null };
  paper_trade: { enabled: boolean };
  live_trade: { enabled: boolean };
}


/** Fields every strategy carries in the list and the detail: version = the version in config.json for one with outputs on
 * (results/<name>/<date>.json every day), else null. */
export interface StrategyResults {
  version: string | null;
}

/** GET /api/team/strategies */
export interface TeamStrategies {
  strategies: (TeamStrategy & StrategyResults & { backtests: number; latest: string | null })[];
}

/** One backtest (a row of experiments). summary.statistics: the backtest statistics; keys are English (Annual Return, Sharpe Ratio, Max Drawdown...), values are strings. */
export interface TeamBacktest {
  run_id: string;
  status: string;
  params: Record<string, unknown>;
  code_version: string;
  data_version: string | null;
  place: string;
  summary: { statistics?: Partial<Record<string, string>>; engine?: string } | null;
  error: string | null;
  started_at: string;
  finished_at: string | null;
  /** curve uploaded (backtest_curves) */
  has_curve: boolean;
  /** The engine (the files that decide results) is the same as this server's code; online this reads as "same as main". null when not recorded, or recorded before 2026-12-03 */
  engine_standard: boolean | null;
  code_same: boolean | null; // the strategy's code fingerprint equals this site's folder (null: not recorded, or recorded before 2026-12-03)
  requested_by: string | null;
  progress: Progress | null;
}

/** GET /api/team/strategies/{name}/curves?ids=...: equity starts at 1 */
export interface TeamCurves {
  curves: { run_id: string; dates: string[]; strategy: number[]; benchmark: (number | null)[] }[];
}

/** GET /api/team/strategies/{name} */
/** The strategy's code in this server (main): null when strategies/<name>/ is not there. */
export interface StrategyCode {
  version: string;
  files: string[];
  /** get_parameter defaults in main.py plus config.json "parameters", as text */
  parameters: Record<string, string>;
  /** set_start_date in main.py */
  start: string | null;
  /** the server's today (US Eastern) */
  today: string;
  /** set_cash / set_benchmark in main.py, else the engine's defaults ($100,000, SPY); cash_set says whether the code sets it */
  cash: number;
  cash_set: boolean;
  benchmark: string;
}
export interface TeamStrategyDetail {
  strategy: TeamStrategy & StrategyResults;
  backtests: TeamBacktest[];
  code: StrategyCode | null;
  /** null when config.json is refused (strategy.config_error says why) */
  config: StrategyConfig | null;
}
/** The fills of a backtest (the engine's trades.csv), newest first */
export type Order = { day: string; symbol: string; quantity: Num; price: Num; fee: Num; tag: string };
export type Orders = { total: number; orders: Order[] };
