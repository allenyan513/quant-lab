/** 一天的评级：各档数量（KpiStrip，每档带占比）和分布条；评级表（按档位筛选的 Chip 带数量、按代码搜、排序、导出 CSV）。
 *  评级页和回测详情共用。档位用 Terminal 的 GradeBadge，表格是 console 的 DataTable。
 *  评级页的行带公司名、行业、市值（接口按评级日从数据目录里拼上的）；回测存下的评级内容里没有，就不显示这三列。 */
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { GradeRow } from "../api/types";
import { GradeBadge } from "../design/grade-badge";
import { Chip, KpiCell, KpiStrip, PanelHead } from "../design/ui";
import { download, toCsv } from "../lib/csv";
import { int, money, num } from "../lib/format";
import { GRADES, REASONS } from "../lib/grades";
import { DataTable, fieldStyle, GradeDist, Tools } from "./console";
import { useBase } from "../lib/product";

const share = (n: number, total: number) => (total ? `${Math.round((100 * n) / total)}%` : "—");

function countsOf(rows: GradeRow[]): Record<string, number> {
  const out: Record<string, number> = {};
  for (const r of rows) out[r.grade ?? "-"] = (out[r.grade ?? "-"] ?? 0) + 1;
  return out;
}

/** 各档数量：KpiStrip 七格（五档带占比；未评级和共用 muted 小一号），下面一条分布条。 */
export function GradeCounts({ rows }: { rows: GradeRow[] }) {
  const n = countsOf(rows);
  const graded = GRADES.reduce((s, g) => s + (n[g] ?? 0), 0);
  return (
    <div className="cx-stack-sm">
      <KpiStrip columns={7}>
        {GRADES.map((g) => (
          <KpiCell key={g} label={<GradeBadge grades={[g]} ticker={g} />} value={int(n[g] ?? 0)} sub={share(n[g] ?? 0, graded)} />
        ))}
        <KpiCell label="未评级" value={int(n["-"] ?? 0)} tone="muted" size="sm" />
        <KpiCell label="共" value={int(rows.length)} tone="muted" size="sm" />
      </KpiStrip>
      <GradeDist counts={n} />
    </div>
  );
}

type Filter = "" | "S" | "A" | "B" | "C" | "D" | "-";

export function GradesTable({ rows, csvName, linkTickers = true }: { rows: GradeRow[]; csvName: string; linkTickers?: boolean }) {
  const base = useBase();
  const [grade, setGrade] = useState<Filter>("");
  const [q, setQ] = useState("");
  const n = useMemo(() => countsOf(rows), [rows]);
  const shown = useMemo(() => {
    const t = q.trim().toUpperCase();
    return rows.filter((r) => (grade === "" || (grade === "-" ? r.grade === null : r.grade === grade)) && (!t || r.ticker.startsWith(t)));
  }, [rows, grade, q]);
  const exportCsv = () => download(`${csvName}.csv`, toCsv(shown as unknown as Record<string, unknown>[], ["ticker", "grade", "rank", "percentile", "reason"]));
  const withCompany = rows.some((r) => r.name);
  const filters: [Filter, string][] = [["", `全部 ${int(rows.length)}`], ...GRADES.map((g) => [g, `${g} ${int(n[g] ?? 0)}`] as [Filter, string]), ["-", `未评级 ${int(n["-"] ?? 0)}`]];
  return (
    <DataTable
      head={
        <PanelHead title="评级" note={`${int(shown.length)} 行`}>
          <Tools>
            {filters.map(([k, label]) => (
              <Chip key={k || "all"} pressed={grade === k} onClick={() => setGrade(k)}>
                <span className="num">{label}</span>
              </Chip>
            ))}
            <input placeholder="按代码搜" value={q} onChange={(e) => setQ(e.target.value)} style={{ ...fieldStyle, width: 140 }} aria-label="按代码搜（前缀）" />
            <Chip onClick={exportCsv}>导出 CSV</Chip>
          </Tools>
        </PanelHead>
      }
      rows={shown}
      rowKey={(r) => r.ticker}
      sort={{ key: "rank" }}
      empty="没有符合条件的行。"
      fit={!withCompany && grade !== "-"}
      scroll
      cols={[
        {
          key: "ticker",
          title: "代码",
          width: 96,
          render: (r) => (linkTickers ? <Link to={`${base}/tickers/${encodeURIComponent(r.ticker)}`} className="num c-accent-ink">{r.ticker}</Link> : <span className="num">{r.ticker}</span>),
        },
        ...(withCompany
          ? [
              { key: "name", title: "公司", render: (r: GradeRow) => <span className="cx-ell" title={r.name ?? undefined}>{r.name ?? "—"}</span>, color: "var(--text-2)" },
              { key: "sector", title: "行业", width: 160, render: (r: GradeRow) => r.sector ?? "—", color: "var(--muted)" },
            ]
          : []),
        { key: "grade", title: "档位", width: 64, render: (r) => <GradeBadge grades={[r.grade]} ticker={r.ticker} />, sort: (r) => (r.grade ? GRADES.indexOf(r.grade) : null) },
        { key: "rank", title: "名次", num: true, width: 80, render: (r) => int(r.rank) },
        { key: "percentile", title: "百分位", num: true, width: 80, render: (r) => num(r.percentile, 1) },
        ...(withCompany ? [{ key: "market_cap", title: "市值", num: true, width: 96, render: (r: GradeRow) => <span className="ui-meta">{money(r.market_cap)}</span> }] : []),
        ...(grade === "-" ? [{ key: "reason", title: "未评级的原因", render: (r: GradeRow) => (r.reason ? REASONS[r.reason] ?? r.reason : ""), color: "var(--muted)" }] : []),
      ]}
    />
  );
}
