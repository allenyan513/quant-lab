/** 一天的评级表：按档位筛选、按代码搜、按列排序、导出 CSV。评级页和回测详情共用。 */
import { useMemo, useState } from "react";
import { Link } from "react-router-dom";
import type { GradeRow } from "../api/types";
import { toCsv, download } from "../lib/csv";
import { int, num } from "../lib/format";
import { GRADES, REASONS } from "../lib/grades";
import { Table } from "./Table";
import { GradeTag } from "./ui";

export function GradeCounts({ rows }: { rows: GradeRow[] }) {
  const n = (g: string | null) => rows.filter((r) => r.grade === g).length;
  return (
    <div className="inline" style={{ gap: 14 }}>
      {GRADES.map((g) => (
        <span key={g} className="inline" style={{ gap: 4 }}>
          <GradeTag grade={g} />
          <span className="num">{n(g)}</span>
        </span>
      ))}
      <span className="inline" style={{ gap: 4 }}>
        <GradeTag grade={null} /> <span className="num">{n(null)}</span>
      </span>
      <span className="meta">共 {rows.length} 只</span>
    </div>
  );
}

export function GradesTable({ rows, csvName, linkTickers = true }: { rows: GradeRow[]; csvName: string; linkTickers?: boolean }) {
  const [grade, setGrade] = useState<string>("");
  const [q, setQ] = useState("");
  const shown = useMemo(() => {
    const t = q.trim().toUpperCase();
    return rows.filter((r) => (grade === "" || (grade === "-" ? r.grade === null : r.grade === grade)) && (!t || r.ticker.startsWith(t)));
  }, [rows, grade, q]);
  const exportCsv = () => download(`${csvName}.csv`, toCsv(shown as unknown as Record<string, unknown>[], ["ticker", "grade", "rank", "percentile", "reason"]));
  return (
    <div className="panel flush">
      <div className="toolbar" style={{ padding: "12px 16px 0" }}>
        <div className="seg">
          {["", ...GRADES, "-"].map((g) => (
            <button key={g} className={grade === g ? "on" : ""} onClick={() => setGrade(g)}>
              {g === "" ? "全部" : g === "-" ? "未评级" : g}
            </button>
          ))}
        </div>
        <input placeholder="按代码搜（前缀）" value={q} onChange={(e) => setQ(e.target.value)} style={{ width: 180 }} />
        <span className="meta">{shown.length} 行</span>
        <span style={{ flex: 1 }} />
        <button onClick={exportCsv}>导出 CSV</button>
      </div>
      <Table
        rows={shown}
        rowKey={(r) => r.ticker}
        sort={{ key: "rank" }}
        empty="没有符合条件的行。"
        cols={[
          {
            key: "ticker",
            title: "代码",
            render: (r) => (linkTickers ? <Link to={`/tickers/${encodeURIComponent(r.ticker)}`} className="num">{r.ticker}</Link> : <span className="num">{r.ticker}</span>),
          },
          { key: "grade", title: "档位", render: (r) => <GradeTag grade={r.grade} />, sort: (r) => (r.grade ? GRADES.indexOf(r.grade) : null) },
          { key: "rank", title: "名次", num: true, render: (r) => int(r.rank) },
          { key: "percentile", title: "百分位", num: true, render: (r) => num(r.percentile, 1) },
          { key: "reason", title: "未评级的原因", render: (r) => (r.reason ? REASONS[r.reason] ?? r.reason : "") },
        ]}
      />
    </div>
  );
}
