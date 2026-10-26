/** The /api calls and what they return (qf/api/*.py; docs/web-design.md section 5:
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
  monthly: Cols;
  daily: { date: string[]; close: Num[] };
  earnings: { announced: string; period_end: string; eps_actual: Num; eps_estimated: Num; revenue_actual: Num; revenue_estimated: Num; sue: Num; ear: Num }[];
  quarters: Record<string, Num | string>[];
  reviews: { ticker: string; first: string; last: string | null; verdict: string; reason: string }[];
  held: { run: string; strategy: string; dates: string[]; weight: number[] }[];
};

async function get<T>(path: string): Promise<T> {
  const r = await fetch(`/api${path}`);
  if (!r.ok) {
    const body = await r.json().catch(() => ({}));
    throw new Error(body.detail ?? `${r.status} ${r.statusText}`);
  }
  return r.json() as Promise<T>;
}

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
};
