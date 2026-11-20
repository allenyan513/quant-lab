/* sweetvaluelab 的 "Terminal" 设计系统里的评级档位徽章（.gbadge、.grade-S … 在 terminal.css）。
 * 来源：quant-trading 提交 c1f7bab4 的 services/web/components/grade-badge.tsx。不要在这里改：在 quant-trading 改，再搬过来。
 * 和原文的差别：Grade 的类型原来从 @qt/shared/api/grades 导入，这里就地定义。
 * 后台的表格里一格只有一个档位，传一个元素的列表（grades={[g]}）。说明文字（"Valuation grade, then Quant grade"）
 * 是网站的两种评级，后台不用 BADGE_ORDER / badgeGrades。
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
/** 网站里是 @qt/shared/api/grades 的类型。 */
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
