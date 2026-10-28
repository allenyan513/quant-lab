/** The /api calls and what they return (qf/api/*.py; web design #84 section 5:
 *  returns are decimals, dates YYYY-MM-DD, months YYYY-MM, series as columns). */

type Num = number | null;
/** Series as columns: `{ date: [...], strategy: [...], ... }`. */
export type Cols = Record<string, (string | number | boolean | null)[]>;

export type Status = {
  store: { root: string; version: string; datasets: { name: string; rows: number | null; written: string | null; note: string }[] };
  sessions: { first: string; last: string; count: number };
  universe: { month: string[]; companies: number[]; eligible: number[]; large: number[] };
  latest: {
    month: string;
    companies: number;
    eligible: number;
    large: number;
    suspects: { sid: string; ticker: string; mcap: number; why: string; shares_x: Num; jump_x: Num }[];
  };
  reviews: { wrong: number; real: number };
  backups: string[];
  runs: number;
};

export type StrategyBrief = {
  name: string;
  class: string;
  summary: string;
  family: string;
  schedule: string;
  fill: string;
  runs: number;
  latest_run: string | null;
};
export type Strategy = StrategyBrief & {
  description: string;
  params: Record<string, unknown>;
  file: string;
  steps: { step: string; what: string; defined_in: string; source: string }[];
  run_list: RunBrief[];
};

export type RunBrief = {
  id: string;
  strategy: string;
  created: string;
  start: string;
  end: string;
  universe: string;
  fill: string;
  data_version: string;
  code_version: string;
  months: number;
  return_year: Num;
  sharpe: Num;
  benchmark: string | null;
  active_month: Num;
  active_t: Num;
  analysis: boolean;
};

export type Summary = Record<"months" | "return / year" | "vol / year" | "Sharpe (no rf)" | "max drawdown" | "best month" | "worst month", Num>;
export type Versus = Record<"strategy / year" | "benchmark / year" | "active / month" | "NW t" | "info ratio" | "months ahead", Num>;
export type Deflated = { trials: number; SR0: number; PSR: number; DSR: number; sharpe: number };

export type Run = {
  id: string;
  config: Record<string, unknown> & { strategy: { name: string; params: Record<string, unknown> }; benchmarks: string[] };
  trials: { family: string; versions: number; runs: number; since: string; registered: boolean; deflated: Record<string, Deflated> } | null;
  headline: RunBrief;
  summary: Record<string, Summary>;
  versus: Record<string, Versus>;
  by_year: Record<string, Num>[];
  monthly: Cols;
  nav: Cols;
  drawdown: Cols;
  costs: { total: Num; turnover_year: Num };
  decisions: string[];
  rolling?: Cols;
  confidence?: { row: string; estimate: Num; low: Num; high: Num }[];
  sectors?: Cols;
  styles?: Cols;
  sectors_active?: Cols;
  styles_active?: Cols;
  attribution?: { row: string; allocation: Num; selection: Num; interaction: Num; total: Num }[];
};

export type Holding = { sid: string; ticker: string | null; name: string | null; sector: string | null; mcap: Num; sue: Num; weight: number };
export type Holdings = {
  date: string;
  dates: string[];
  holdings: Holding[];
  trades: (Holding & { before: number; after: number; action: "buy" | "sell" | "resize" })[];
};

export type UniverseRow = { sid: string; ticker: string; name: string | null; sector: string | null; mcap: Num; price: Num; ret: Num; eligible: boolean; sue: Num; verdict: "wrong" | "real" | null };
export type Universe = { month: string; months: string[]; count: number; companies: UniverseRow[] };

export type CompanyHit = { sid: string; ticker: string; name: string | null; sector: string | null; mcap: Num; month: string; last_month: string };
export type Company = {
  sid: string;
  ticker: string;
  name: string | null;
  sector: string | null;
  industry: string | null;
  exchange: string | null;
  first_month: string | null;
  last_month: string | null;
  /** ticker, mcap, price, ret, eligible, size_group (P6's dollar group), cap_rank and tier (qf/data/sizes.py) by month */
  monthly: Cols;
  daily: { date: string[]; close: Num[] };
  earnings: { announced: string; period_end: string; eps_actual: Num; eps_estimated: Num; revenue_actual: Num; revenue_estimated: Num; sue: Num; ear: Num }[];
  quarters: Record<string, Num | string>[];
  reviews: { ticker: string; first: string; last: string | null; verdict: string; reason: string }[];
  held: { run: string; strategy: string; dates: string[]; weight: number[] }[];
};

export type BacktestIn = { strategy: string; start: string; end: string; fill: string | null; costs: string; engine: string; label: string };
export type BacktestOptions = { fills: string[]; costs: string[]; engines: string[]; sessions: { first: string; last: string } };
export type StudyIn = { start: string; end: string; universe: "qf" | "p6" };
export type BacktestResult = { run: string; family: string; version: string; versions: number; runs: number };
/** A job: a backtest (the default) or a factor study (`Job<StudyParams, StudyResult>`). */
export type Job<P = BacktestIn, R = BacktestResult> = {
  id: string;
  kind: "backtest" | "study" | "ibkr";
  params: P;
  /** The same thing on the command line. */
  command: string;
  status: "queued" | "running" | "done" | "failed";
  created: string;
  started: string | null;
  seconds: Num;
  /** How many jobs run before this one. */
  ahead: number;
  result: R | null;
  error: string | null;
};
export const active = (j: { status: Job["status"] }) => j.status === "queued" || j.status === "running";

/** The size tiers of qf/research/ic.py (SIZES): market-cap rank 1-500 / 501-1500 / 1501-3000 each month. */
export const SIZES = ["all", "large", "mid", "small"] as const;
export type Size = (typeof SIZES)[number];
export type StudyEntry = { id: string; created: string; version: string; config: Partial<StudyIn> & Record<string, unknown>; results: Partial<Record<Size, { IC: Num; "NW t": Num; months: number }>> };
export type FactorBrief = { name: string; label: string; group: string; what: string; studies: number; versions: number; last: StudyEntry | null };
export type Factor = { name: string; label: string; group: string; what: string; history: StudyEntry[] };
export type StudyParams = StudyIn & { factor: string };
export type StudyView = {
  ic: { month: string[]; ic: Num[] };
  by_year: { year: string; ic: Num }[];
  years_positive: string;
  since_2023: Num;
  fifths: { q: string; mean: Num; median: Num }[];
  fifths_t: Num;
  fifths_months: number;
  decay: { horizon: string; IC: Num; "NW t": Num; months: number; "IC autocorr": Num }[];
};
export type StudyResult = {
  factor: string;
  family: string;
  version: string;
  versions: number;
  runs: number;
  table: { universe: Size; IC: Num; "NW t": Num; months: number; "IC > 0": Num; "stocks / month": Num }[];
  universes: Record<Size, StudyView>;
};

export type Verdict = "wrong" | "real";
export type Review = { sid: string; ticker: string; first: string; last: string | null; verdict: Verdict; reason: string; name?: string | null };
export type Reviews = { reviews: Review[]; reasons: string[]; checks: { large: number; shares_x: number; turnover: number; jump_x: number } };
export type Suspect = {
  sid: string;
  ticker: string;
  name: string | null;
  sector: string | null;
  mcap: number;
  prev_mcap: Num;
  price: Num;
  ret: Num;
  shares_x: Num;
  turnover: Num;
  jump_x: Num;
  why: "shares" | "jump" | "shares+jump";
};
export type Suspects = { month: string; months: string[]; counts: Record<string, number>; suspects: Suspect[]; verdicts: Review[] };
export type ReviewIn = { sid: string; first: string; last: string | null; verdict: Verdict; reason: string };
/** qf/data/spikes.py: a daily close that jumped and came back the next session. */
export type PriceSuspect = { sid: string; ticker: string; name: string | null; date: string; before: Num; adj_close: number; after: Num; ret: number; next_ret: Num };
export type PriceSuspects = { since: string; last: string; min_mcap: number | null; suspects: PriceSuspect[] };
export type PriceReview = { sid: string; ticker: string; date: string; verdict: Verdict; reason: string; name?: string | null };
export type PriceReviews = { reviews: PriceReview[]; checks: { spike: number; recover: number; min_mcap: number; look_back: number } };
export type PriceReviewIn = { sid: string; date: string; verdict: Verdict; reason: string };

export type NextStep = { what: string; commands: string[]; then: string };
export type ShadowBrief = {
  name: string;
  summary: string;
  ledger: boolean;
  next: NextStep;
  registered?: string;
  first_decision?: string;
  account?: number;
  nav?: number;
  return?: number;
  last_marked?: string | null;
  pending?: string | null;
  decisions?: number;
};
export type ShadowList = { last_session: string; root: string; strategies: ShadowBrief[] };
export type Shadow = {
  name: string;
  registration: Record<string, unknown> & { account: number; first_decision: string; registered: string; fill: string };
  state: { cash: number; nav: number; last_marked: string | null; pending: string | null };
  positions: { sid: string; value: number; ticker: string | null; name: string | null; sector: string | null; weight: number }[];
  decisions: { date: string; orders: number; buys: number; sells: number; fills: number; filled: string | null }[];
  marks: Cols;
  compare: Cols | null;
  next: NextStep;
};
export type ShadowCheckRow = { sid: string; ticker: string | null; paper: number; backtest: number; status: "same" | "weight" | "paper only" | "backtest only"; in_universe: boolean };
export type ShadowDecision = {
  date: string;
  decision: { sid: string; ticker: string; target_weight: number; price: Num; target_shares: number; current_shares: number; order_shares: number; cost_rate: Num }[];
  orders: { ticker: string; side: "BUY" | "SELL"; shares: number; ref_price: Num }[];
  fills: { date: string; sid: string; ticker: string; shares: number; price: number; cost: number }[];
  check: { rows: ShadowCheckRow[]; same: number; companies: number } | null;
};

export type IbkrOrder = {
  sid: string;
  ticker: string;
  side: "BUY" | "SELL";
  shares: number;
  ref_price: number;
  con_id?: number;
  order_id?: number;
  status?: string;
  filled?: number;
  errors?: string[];
};
export type IbkrOrders = {
  decided: string;
  fill_session: string;
  close: string;
  ref: string;
  order_type: string;
  status: "proposed" | "submitted" | "partial" | "done" | "expired";
  created: string;
  nav: number;
  submitted?: string;
  by?: string;
  orders: IbkrOrder[];
};
export type IbkrStatus = {
  registered: boolean;
  capital?: number;
  account?: string;
  cash?: number;
  shares?: Record<string, number>;
  last_marked?: string | null;
  nav?: Num;
  return?: Num;
  latest_orders?: { decided: string; fill_session: string; status: IbkrOrders["status"]; ref: string; orders: number } | null;
};
export type IbkrList = { root: string; strategies: (IbkrStatus & { name: string; summary: string })[] };
export type IbkrLimits = { capital: number; order_type: string; min_trade: number; max_order: number; max_orders: number; max_sleeve: number; cutoff_minutes: number; data_ready: string };
export type Ibkr = {
  name: string;
  summary: string;
  params: Record<string, unknown>;
  fill: string;
  commands: { run: string; submit: string; sync: string };
  registered: boolean;
  limits: IbkrLimits;
  book?: Record<string, unknown> & { capital: number; account: string; order_type: string; registered: string };
  state?: { cash: number; last_marked: string | null };
  positions?: { ticker: string; shares: number; price: Num; value: Num }[];
  marks?: { date: string; nav: number; cash: number; holdings: number; positions: number }[];
  orders?: { decided: string; fill_session: string; status: IbkrOrders["status"]; ref: string; submitted: string | null; by: string | null; count: number }[];
  latest?: IbkrOrders | null;
  decision?: { sid: string; ticker: string; target_weight: number; price: Num; held: number; target_shares: number; order_shares: number }[];
  fills?: { exec_id: string; time: string; ref: string; ticker: string; shares: number; price: number; commission: number }[];
};
export type IbkrCheck = { check: string; ok: boolean; detail: string };
export type IbkrChecks =
  | { connected: true; account: { account: string; net_liquidation?: number; available_funds?: number; cash?: number }; positions: Record<string, number>; checks: IbkrCheck[] | null; ref?: string }
  | { connected: false; error: string };
export type IbkrRun = { synced: { new_fills: number }; decided: string | null; fill_session?: string; orders?: number; nav?: number; day?: string; note?: string };

async function get<T>(path: string, init?: RequestInit): Promise<T> {
  const r = await fetch(`/api${path}`, init);
  if (!r.ok) {
    const body = await r.json().catch(() => ({}));
    // Our own refusals are a sentence; FastAPI's request checks are a list.
    const detail = typeof body.detail === "string" ? body.detail : body.detail && JSON.stringify(body.detail);
    throw new Error(detail ?? `${r.status} ${r.statusText}`);
  }
  return r.json() as Promise<T>;
}

const post = <T>(path: string, body: unknown) =>
  get<T>(path, { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });

const q = (params: Record<string, string | number | undefined>) => {
  const s = new URLSearchParams(Object.entries(params).filter(([, v]) => v !== undefined && v !== "").map(([k, v]) => [k, String(v)]));
  return s.toString() ? `?${s}` : "";
};

export const api = {
  status: () => get<Status>("/status"),
  strategies: () => get<StrategyBrief[]>("/strategies"),
  strategy: (name: string) => get<Strategy>(`/strategies/${encodeURIComponent(name)}`),
  runs: () => get<RunBrief[]>("/runs"),
  run: (id: string) => get<Run>(`/runs/${encodeURIComponent(id)}`),
  holdings: (id: string, date?: string) => get<Holdings>(`/runs/${encodeURIComponent(id)}/holdings${q({ date })}`),
  universe: (month?: string, minMcap?: number) => get<Universe>(`/universe${q({ month, min_mcap: minMcap })}`),
  search: (text: string) => get<CompanyHit[]>(`/companies${q({ q: text })}`),
  company: (sid: string) => get<Company>(`/companies/${encodeURIComponent(sid)}`),
  backtestOptions: () => get<BacktestOptions>("/backtests/options"),
  startBacktest: (b: BacktestIn) => post<Job>("/backtests", b),
  jobs: () => get<Job[]>("/jobs"),
  job: (id: string) => get<Job>(`/jobs/${encodeURIComponent(id)}`),
  study: (id: string) => get<Job<StudyParams, StudyResult>>(`/jobs/${encodeURIComponent(id)}`),
  factors: () => get<FactorBrief[]>("/factors"),
  factor: (name: string) => get<Factor>(`/factors/${encodeURIComponent(name)}`),
  shadowList: () => get<ShadowList>("/shadow"),
  shadow: (name: string) => get<Shadow>(`/shadow/${encodeURIComponent(name)}`),
  shadowDecision: (name: string, day: string) => get<ShadowDecision>(`/shadow/${encodeURIComponent(name)}/decisions/${day}`),
  ibkrList: () => get<IbkrList>("/ibkr-paper"),
  ibkr: (name: string) => get<Ibkr>(`/ibkr-paper/${encodeURIComponent(name)}`),
  ibkrChecks: (name: string) => get<IbkrChecks>(`/ibkr-paper/${encodeURIComponent(name)}/checks`),
  ibkrRun: (name: string) => post<Job<{ strategy: string }, IbkrRun>>(`/ibkr-paper/${encodeURIComponent(name)}/run`, {}),
  ibkrJob: (id: string) => get<Job<{ strategy: string }, IbkrRun>>(`/jobs/${encodeURIComponent(id)}`),
  ibkrSubmit: (name: string, ref: string) => post<IbkrOrders>(`/ibkr-paper/${encodeURIComponent(name)}/submit`, { ref }),
  ibkrSync: (name: string) => post<{ new_fills: number; cash: number }>(`/ibkr-paper/${encodeURIComponent(name)}/sync`, {}),
  capReviews: () => get<Reviews>("/caps/reviews"),
  capSuspects: (month?: string) => get<Suspects>(`/caps/suspects${q({ month })}`),
  addReview: (b: ReviewIn) => post<{ line: string; file: string }>("/caps/reviews", b),
  priceReviews: () => get<PriceReviews>("/prices/reviews"),
  priceSuspects: (since?: string, all?: boolean) => get<PriceSuspects>(`/prices/suspects${q({ since, all: all ? 1 : undefined })}`),
  addPriceReview: (b: PriceReviewIn) => post<{ line: string; file: string }>("/prices/reviews", b),
  startStudy: (name: string, b: StudyIn) => post<Job<StudyParams, StudyResult>>(`/factors/${encodeURIComponent(name)}/study`, b),
};
