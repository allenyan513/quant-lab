/** The /api calls and what they return (qf/api/*.py; docs/web-design.md section 5:
 *  returns are decimals, dates YYYY-MM-DD, months YYYY-MM, series as columns). */

export type Status = {
  store: { root: string; version: string; datasets: { name: string; rows: number | null; written: string | null; note: string }[] };
  sessions: { first: string; last: string; count: number };
  universe: { month: string[]; companies: number[]; eligible: number[]; large: number[] };
  latest: {
    month: string;
    companies: number;
    eligible: number;
    large: number;
    suspects: { sid: string; ticker: string; mcap: number; why: string; shares_x: number | null; jump_x: number | null }[];
  };
  reviews: { wrong: number; real: number };
  backups: string[];
  runs: number;
};

async function get<T>(path: string): Promise<T> {
  const r = await fetch(`/api${path}`);
  if (!r.ok) {
    const body = await r.json().catch(() => ({}));
    throw new Error(body.detail ?? `${r.status} ${r.statusText}`);
  }
  return r.json() as Promise<T>;
}

export const api = {
  status: () => get<Status>("/status"),
};
