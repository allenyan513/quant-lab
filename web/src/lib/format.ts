/** Numbers as the pages print them (always inside a `.num` element). */

export const int = (v: number) => v.toLocaleString("en-US");

/** A market cap: $3,086B, $15.3B, $840M. */
export function cap(v: number): string {
  if (v >= 100e9) return `$${int(Math.round(v / 1e9))}B`;
  if (v >= 1e9) return `$${(v / 1e9).toFixed(1)}B`;
  return `$${Math.round(v / 1e6)}M`;
}

/** An ISO timestamp as "10-26 13:52" in local time (the year is in the title). */
export function when(iso: string | null): string {
  if (!iso) return "—";
  const d = new Date(iso);
  const p = (n: number) => String(n).padStart(2, "0");
  return `${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

/** A decimal as a percent: 0.0123 -> "+1.23%" (signed) or "1.23%". */
export function pct(v: number | null | undefined, digits = 1, signed = true): string {
  if (v == null || Number.isNaN(v)) return "—";
  const s = (v * 100).toFixed(digits);
  return `${signed && v > 0 ? "+" : ""}${s}%`;
}

/** A plain number with fixed decimals, "—" when missing. */
export function fixed(v: number | null | undefined, digits = 2, signed = false): string {
  if (v == null || Number.isNaN(v)) return "—";
  return `${signed && v > 0 ? "+" : ""}${v.toFixed(digits)}`;
}

/** The tone class of a signed number: c-up above zero, c-down below. */
export const tone = (v: number | null | undefined) => (v == null ? undefined : v > 0 ? "c-up" : v < 0 ? "c-down" : undefined);

/** Seconds as "42 秒" or "3 分 05 秒". */
export function duration(s: number | null | undefined): string {
  if (s == null) return "—";
  const n = Math.round(s);
  return n < 60 ? `${n} 秒` : `${Math.floor(n / 60)} 分 ${String(n % 60).padStart(2, "0")} 秒`;
}
