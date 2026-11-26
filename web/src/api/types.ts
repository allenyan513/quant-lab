/** Types of API return values.
 * Dates are YYYY-MM-DD strings; timestamps are ISO strings with a time zone. Backend samples live in tests/web/shapes/,
 * and src/api/shapes.check.ts makes tsc check that the samples match the types here. */

export type Num = number | null;
export type Grade = "S" | "A" | "B" | "C" | "D";
/** Key of a strategy (product). The list is in the backend registry (GET /api/products), so here it is just a string. */
export type Product = string;
export type RunProduct = Product | "data" | "features";

// -- Overview --
export type BoardCell = {
  product: RunProduct;
  as_of: string;
  model_version: string;
  role: string;
  status: string;
  error_kind: string | null;
  attempt: number;
  started_at: string | null;
  finished_at: string | null;
  data_through: string | null;
  universe_size: number | null;
  counts: Record<string, number> | null;
  published: boolean;
};
export type ProductState = {
  product: Product;
  as_of: string;
  primary: string | null;
  state: string;
  published_at: string | null;
  last_published: { as_of: string; model_version: string; published_at: string; seq: number } | null;
};
export type Alert = { level: "block" | "warn"; kind: string; text: string; link: string | null };
export type Overview = {
  as_of: string;
  now: string;
  data: {
    updated_through: string | null;
    version: string | null;
    checks: { day: string | null; block_failed: number; warn_failed: number };
  };
  products: ProductState[];
  board: BoardCell[];
  alerts: Alert[];
};

// -- Grades --
/** reason only exists on rows that got no grade (in the grades stored by a backtest, graded rows don't have this key). */
export type GradeRow = {
  ticker: string;
  grade: Grade | null;
  rank: number | null;
  percentile: Num;
  reason?: string | null;
  /** Only in /api/grades/{date}/{model} (the value in the data directory as of the grade date); not in the grades stored by a backtest. */
  name?: string | null;
  sector?: string | null;
  market_cap?: Num;
};
export type GradeDays = { product: string; model: string | null; models: string[]; days: string[] };
export type GradeDay = {
  head: {
    as_of: string;
    model_version: string;
    role: string;
    data_through: string | null;
    universe_name: string | null;
    universe_size: number | null;
    counts: Record<string, number> | null;
    schema_version: number | null;
    payload_hash: string | null;
    published_seq: number | null;
    published_at: string | null;
    code_version: string | null;
    data_version: string | null;
    run_id: string;
  };
  rows: GradeRow[];
  days: string[];
};
export type Agreement = { as_of: string; both_graded: number; same_grade: Num; rank_corr: Num };
export type Compare = {
  models: string[];
  a: string | null;
  b: string | null;
  date: string | null;
  series: Agreement[];
  crosstab: { grade_a: Grade | null; grade_b: Grade | null; n: number }[];
  /** The numbers for that day, computed by the backend with compare.compare (same definition as `ql grades compare`).
   * overlap = rows in both / the smaller side; same_grade and within_one are the share among rows graded on both sides. */
  summary: {
    a: number;
    b: number;
    both: number;
    overlap: number;
    graded: number;
    same_grade: Num;
    within_one: Num;
    rank_corr: Num;
  } | null;
};
export type TickerHistory = {
  ticker: string;
  models: string[];
  /** Company info from the data directory as of the latest grade date; null if the data directory is missing or has no entry. */
  company: { name: string | null; sector: string | null; market_cap: Num } | null;
  rows: { as_of: string; model_version: string; grade: Grade | null; rank: number | null; percentile: Num; reason: string | null }[];
};

// -- Versions (the API path is still /models) --
export type Assignment = { role: string; effective_from: string; effective_to: string | null; set_at: string; set_by: string; note: string };
export type Model = {
  model_version: string;
  product: Product;
  schema_version: number;
  universe: string;
  description: string | null;
  model_file: string | null;
  created_at: string;
  assignments: Assignment[];
  role: string | null;
  upcoming: Assignment[];
};
export type Models = { today: string; models: Model[] };

// -- Version scores (quantlab/sweetvaluelab/scores.py) --
export type ScoreBrief = {
  horizon: number;
  days: number;
  ic_mean: Num;
  ic_t: Num;
  spread: Num;
  beat: Num;
  recent: { days: number; ic_mean: Num; ic_t: Num };
};
export type Scores = { product: Product; main_metric: string; by_version: Record<string, ScoreBrief> };
export type ScorePoint = { as_of: string; ic: number; cum: number; in_sample: boolean; live: boolean };
export type VersionScores = {
  model_version: string;
  product: Product;
  main_metric: string;
  horizons: { horizon: number; days: number; live_days: number }[];
  trained_through: string | null;
  horizon: number;
  segment: string;
  days: number;
  in_sample_days: number;
  first: string | null;
  last: string | null;
  ic_mean: Num;
  ic_t: Num;
  ic_positive: Num;
  spread: Num;
  spread_t: Num;
  beat: Num;
  beat_t: Num;
  grades: Record<string, Num>;
  points: ScorePoint[];
};

// -- Jobs --
export type Run = {
  run_id: string;
  product: RunProduct;
  as_of: string;
  model_version: string;
  role: string;
  status: string;
  attempt: number;
  execution: string | null;
  qc_project_id: number | null;
  compile_id: string | null;
  backtest_id: string | null;
  code_hash: string | null;
  started_at: string;
  finished_at: string | null;
  error_kind: string | null;
  error: string | null;
  data_through: string | null;
  selected_on: string | null;
  universe_name: string | null;
  universe_size: number | null;
  counts: Record<string, number> | null;
  schema_version: number | null;
  payload_hash: string | null;
  published_seq: number | null;
  published_at: string | null;
  code_version: string | null;
  data_version: string | null;
};
export type Runs = { runs: Run[]; models: string[]; next_before: string | null };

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
};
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
export type BacktestCompare = {
  backtests: { run_id: string; run: RunJson | null; summary: Summary | null; monthly: { date: string; main: Num }[] }[];
};
export type Payload = {
  as_of: string;
  model_version: string;
  counts: Record<string, number>;
  universe: { name: string; size: number };
  grades: GradeRow[];
};
export type Strategy = {
  name: string;
  files: string[];
  description: string;
  params: Record<string, string>;
  doc: string;
  latest: { run_id: string; name: string; status: string; summary: Partial<Summary> | null; started_at: string; finished_at: string | null } | null;
  backtests: number;
  live: boolean;
};
export type Strategies = { strategies: Strategy[] };
export type Factor = {
  name: string;
  source: string;
  note: string;
  quarters: number;
  bars: number;
  coverage: Num;
  latest: { factor: string; run_id: string; status: string; summary: Partial<Summary> | null; started_at: string } | null;
};
export type Factors = { on: string | null; factors: Factor[] };
/** A trading strategy (product): registry entry in quantlab/sweetvaluelab/products.py. */
export type ProductInfo = {
  key: string;
  title: string;
  horizon: string;
  summary: string;
  needs_primary: boolean;
  max_daily_changed: number;
  v1_prefix: string | null;
  studies: string[];
  algorithms: string[];
  /** Horizons (trading days) the version's scores are checked against; the first is the official one. */
  score_horizons: number[];
  /** beat = share of S-grade rows that beat SPY minus the share over all rows; spread = mean return of S minus D. */
  main_metric: string;
};
export type ProductList = { products: ProductInfo[] };
export type Studies = {
  studies: (Experiment & { product: string | null })[];
  groups: { name: string; runs: number; trials: number; latest: string; product: string | null }[];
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
/** What to do once blocked. manual: grade dates the schedule will not backfill and that need a manual run, already sorted in backfill order (latest first). */
export type Release = { next_run: string; next_as_of: string; missed: string[]; manual: string[]; actions_url: string };
export type Blocked = {
  blocked: { day: string; attempts: number; first_failed_at: string; last_failed_at: string; checks: BlockedCheck[]; pending: number; release: Release } | null;
};
export type Suspect = { sid: number; symbol: string | null; date: string; value: Num; reason: string; last_date: string; days: number };
export type ReviewKind = "cap" | "price" | "split";
/** since: cap and price only look at this day onward (the console only scans the last year; use `ql data suspects --from` for older); null for split. */
export type Suspects = { kind: ReviewKind; since: string | null; suspects: Suspect[] };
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
 * member=false: signed in but not yet a lab member (needs an invite code), or disabled (disabled). */
export interface LabMe {
  kind: string;
  member: boolean;
  disabled: boolean;
  role: "admin" | "member" | null;
  user_id: string | null;
  email: string | null;
  name: string | null;
}

/** A registered strategy (quantlab/engine/registry.py, registered with `ql new`). */
export interface TeamStrategy {
  name: string;
  title: string;
  description: string;
  owner: string;
  owner_email: string | null;
  created_at: string;
}

/** GET /api/team/strategies */
export interface TeamStrategies {
  strategies: (TeamStrategy & { backtests: number; latest: string | null })[];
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
  /** The engine (fill rules, statistics) is the same as this server's code; online this reads as "same as main". null for old backtests with no fingerprint */
  engine_standard: boolean | null;
}

/** GET /api/team/strategies/{name}/curves?ids=...: equity starts at 1 */
export interface TeamCurves {
  curves: { run_id: string; dates: string[]; strategy: number[]; benchmark: (number | null)[] }[];
}

/** GET /api/team/strategies/{name} */
export interface TeamStrategyDetail {
  strategy: TeamStrategy;
  backtests: TeamBacktest[];
}
