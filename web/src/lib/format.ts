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
