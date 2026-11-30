/** Date and number formatting. Dates are always YYYY-MM-DD; timestamps are shown in US Eastern time. */

const NY = "America/New_York";

export function day(v: string | null | undefined): string {
  return v ? v.slice(0, 10) : "—";
}

/** Timestamp -> US Eastern "YYYY-MM-DD HH:MM". */
export function time(v: string | null | undefined, withDate = true): string {
  if (!v) return "—";
  const d = new Date(v);
  if (Number.isNaN(d.getTime())) return v;
  const parts = Object.fromEntries(
    new Intl.DateTimeFormat("en-CA", {
      timeZone: NY,
      year: "numeric",
      month: "2-digit",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hourCycle: "h23",
    })
      .formatToParts(d)
      .map((p) => [p.type, p.value]),
  );
  const hm = `${parts.hour}:${parts.minute}`;
  return withDate ? `${parts.year}-${parts.month}-${parts.day} ${hm}` : hm;
}

export function num(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return v.toLocaleString("en-US", { minimumFractionDigits: digits, maximumFractionDigits: digits });
}

export function int(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return Math.round(v).toLocaleString("en-US");
}

/** Signed number: +1.23 / -0.50. */
export function signed(v: number | null | undefined, digits = 2): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return (v > 0 ? "+" : "") + num(v, digits);
}

/** A 0-1 ratio -> percent. */
export function pct(v: number | null | undefined, digits = 1): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return `${num(v * 100, digits)}%`;
}

/** Large amounts: $1.2B / $350M. */
export function money(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  const a = Math.abs(v);
  if (a >= 1e12) return `$${num(v / 1e12, 2)}T`;
  if (a >= 1e9) return `$${num(v / 1e9, 2)}B`;
  if (a >= 1e6) return `$${num(v / 1e6, 1)}M`;
  return `$${num(v, 2)}`;
}

/** Elapsed time between two timestamps: "3 min 20 s". */
export function duration(from: string | null | undefined, to: string | null | undefined): string {
  if (!from || !to) return "—";
  const s = Math.round((new Date(to).getTime() - new Date(from).getTime()) / 1000);
  if (!Number.isFinite(s) || s < 0) return "—";
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${s % 60}s`;
  return `${Math.floor(s / 3600)}h ${Math.floor((s % 3600) / 60)}m`;
}

/** Run parameters as `k=v k=v`; "(defaults)" when none. */
export function params(p: Record<string, unknown>): string {
  const s = Object.entries(p).map(([k, v]) => `${k}=${v}`).join(" ");
  return s || "(defaults)";
}

/** A code version for people: a git commit reads "main@<commit>"; a Cloud Run revision (the build passed no commit) reads
 * "main (deployment <revision>)", so it is never mistaken for a commit. */
export function codeLabel(v: string | null | undefined): string {
  if (!v) return "—";
  return /^[0-9a-f]{7,40}(-dirty)?$/.test(v) ? `main@${v}` : `main (deployment ${v})`;
}

/** Whole dollars with separators: $1,000,000; a minus sign for negatives. */
export function dollars(v: number | null | undefined): string {
  if (v === null || v === undefined || Number.isNaN(v)) return "—";
  return (v < 0 ? "−$" : "$") + int(Math.round(Math.abs(v)));
}
