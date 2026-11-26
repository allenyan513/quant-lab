/* Grade badge of sweetvaluelab's "Terminal" design system (.gbadge, .grade-S ... are in terminal.css).
 * Source: services/web/components/grade-badge.tsx at quant-trading commit c1f7bab4. Do not edit here: change it in quant-trading, then copy it over.
 * Difference from the original: the Grade type was imported from @qt/shared/api/grades; here it is defined in place.
 * A cell in the console tables holds only one grade, so pass a list of one element (grades={[g]}). The explanatory text ("Valuation grade, then Quant grade")
 * is about the site's two kinds of grades; the console does not use BADGE_ORDER / badgeGrades.
 */
/**
 * A stock's grade as one badge (2026-11-12, the owner's call; site-wide since
 * 2026-11-13): the letters side by side in a single rounded block — "SS", "DA" —
 * each in its band's colour (`.grade-<letter>` in globals.css, shared with every
 * tile). To a reader it is one measure, the stock's Grade, drawn the same way in
 * every table, the stock header and the home page's cards; which model gave
 * which letter is the manual's business and the stock page's detail sections'
 * (each says which letter of the Grade it explains), not the row's.
 *
 * The letters come as a LIST, in the order the site fixes (`badgeGrades`: the
 * Valuation grade, then the Quant grade), so a third grade is one more entry. A
 * missing one is a grey "–" in its place, so the badge keeps its width in a
 * column.
 *
 * Sizes: the default is a table cell's; `md` the stock header's, at the height
 * of the close beside it; `lg` the home page's grade card.
 *
 * The letter only (#990): no rank, score or band cut.
 */
/** On the site this is the type from @qt/shared/api/grades. */
export type Grade = "S" | "A" | "B" | "C" | "D";

/** A row's grades in the badge's order: Valuation, then Quant. */
export const badgeGrades = (g: { valuation: Grade | null; quant: Grade | null } | null | undefined): [Grade | null, Grade | null] => [g?.valuation ?? null, g?.quant ?? null];

/** What a badge's letters are, in words, for a hover line: "Valuation grade, then Quant grade". */
export const BADGE_ORDER = "Valuation grade, then Quant grade";

export function GradeBadge({ grades, ticker, size }: { grades: readonly (Grade | null)[]; ticker: string; size?: "md" | "lg" }) {
  const word = grades.map((g) => g ?? "–").join("");
  const graded = grades.some((g) => g !== null);
  return (
    <span className={size ? `gbadge gbadge-${size}` : "gbadge"} role="img" aria-label={graded ? `${ticker} grade ${word}` : `${ticker} is not graded`}>
      {grades.map((g, i) => (
        <span key={i} className={g ? `gbadge-l grade-${g}` : "gbadge-l gbadge-none"}>
          {g ?? "–"}
        </span>
      ))}
    </span>
  );
}
