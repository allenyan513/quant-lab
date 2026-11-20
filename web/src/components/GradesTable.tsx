/** 一天的评级表：按档位筛选、按代码搜、按列排序、导出 CSV。评级页和回测详情共用。
 *  档位用 Terminal 的 GradeBadge（和网站同一个样子），筛选用 Segmented，表格是 console 的 DataTable。 */
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { GradeRow } from "../api/types";
import { GradeBadge } from "../design/grade-badge";
import { Chip, KpiCell, KpiStrip, Segmented } from "../design/ui";
import { download, toCsv } from "../lib/csv";
import { int, num } from "../lib/format";
import { GRADES, REASONS } from "../lib/grades";
import { DataTable, fieldStyle } from "./console";

/** 各档数量：一条 KPI，档位的字母用 GradeBadge。 */
export function GradeCounts({ rows }: { rows: GradeRow[] }) {
  const n = (g: string | null) => rows.filter((r) => r.grade === g).length;
  return (
    <KpiStrip columns={7}>
      {GRADES.map((g) => (
        <KpiCell key={g} label={<GradeBadge grades={[g]} ticker={g} />} value={int(n(g))} />
      ))}
      <KpiCell label="未评级" value={int(n(null))} tone="muted" />
      <KpiCell label="共" value={int(rows.length)} />
    </KpiStrip>
  );
}

type Filter = "" | "S" | "A" | "B" | "C" | "D" | "-";

export function GradesTable({ rows, csvName, linkTickers = true }: { rows: GradeRow[]; csvName: string; linkTickers?: boolean }) {
  const [grade, setGrade] = useState<Filter>("");
  const [q, setQ] = useState("");
  const shown = useMemo(() => {
    const t = q.trim().toUpperCase();
    return rows.filter((r) => (grade === "" || (grade === "-" ? r.grade === null : r.grade === grade)) && (!t || r.ticker.startsWith(t)));
  }, [rows, grade, q]);
  const exportCsv = () => download(`${csvName}.csv`, toCsv(shown as unknown as Record<string, unknown>[], ["ticker", "grade", "rank", "percentile", "reason"]));
  return (
    <DataTable
      head={
        <div className="cx-foot">
          <Segmented<Filter>
            value={grade}
            onChange={setGrade}
            options={[{ key: "", label: "全部" }, ...GRADES.map((g) => ({ key: g as Filter, label: g })), { key: "-", label: "未评级" }]}
          />
          <input placeholder="按代码搜（前缀）" value={q} onChange={(e) => setQ(e.target.value)} style={{ ...fieldStyle, width: 180 }} />
          <span className="num">{shown.length} 行</span>
          <span className="cx-grow" />
          <Chip onClick={exportCsv}>导出 CSV</Chip>
        </div>
      }
      rows={shown}
      rowKey={(r) => r.ticker}
      sort={{ key: "rank" }}
      empty="没有符合条件的行。"
      cols={[
        {
          key: "ticker",
          title: "代码",
          render: (r) => (linkTickers ? <Link to={`/tickers/${encodeURIComponent(r.ticker)}`} className="num c-accent-ink">{r.ticker}</Link> : <span className="num">{r.ticker}</span>),
        },
        { key: "grade", title: "档位", render: (r) => <GradeBadge grades={[r.grade]} ticker={r.ticker} />, sort: (r) => (r.grade ? GRADES.indexOf(r.grade) : null) },
        { key: "rank", title: "名次", num: true, render: (r) => int(r.rank) },
        { key: "percentile", title: "百分位", num: true, render: (r) => num(r.percentile, 1) },
        { key: "reason", title: "未评级的原因", render: (r) => (r.reason ? REASONS[r.reason] ?? r.reason : ""), color: "var(--muted)" },
      ]}
    />
  );
}
