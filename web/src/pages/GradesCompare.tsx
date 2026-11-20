/** 两个模型的对比：每天的同档比例和名次相关；选一天看 5 × 5 的交叉表。 */
import { useNavigate, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Compare, Grade } from "../api/types";
import { Lines } from "../charts";
import { Empty, Load } from "../components/states";
import { GradeTag, PageHead, Tabs } from "../components/ui";
import { int, num } from "../lib/format";
import { GRADES } from "../lib/grades";
import { GRADE_TABS } from "./Grades";

export default function GradesCompare() {
  const [params] = useSearchParams();
  const nav = useNavigate();
  const a = params.get("a") ?? undefined;
  const b = params.get("b") ?? undefined;
  const date = params.get("date") ?? undefined;
  const q = useApi<Compare>(`/grades/compare${qs({ a, b, date })}`);
  const set = (k: string, v: string) => {
    const next = Object.fromEntries(params.entries());
    next[k] = v;
    if (k !== "date") delete next.date;
    nav(`/grades/compare${qs(next)}`);
  };
  return (
    <>
      <PageHead title="评级" sub="两个模型在同一天的评级差多少" />
      <Tabs items={GRADE_TABS} />
      <Load q={q}>
        {(c) => (
          <div className="stack">
            <div className="toolbar">
              {(["a", "b"] as const).map((k) => (
                <label key={k} className="field">
                  模型 {k.toUpperCase()}
                  <select value={c[k] ?? ""} onChange={(e) => set(k, e.target.value)}>
                    {c.models.map((m) => (
                      <option key={m}>{m}</option>
                    ))}
                  </select>
                </label>
              ))}
              <label className="field">
                交叉表的日期
                <select value={c.date ?? ""} onChange={(e) => set("date", e.target.value)}>
                  {[...c.series].reverse().map((s) => (
                    <option key={s.as_of}>{s.as_of}</option>
                  ))}
                </select>
              </label>
            </div>
            {!c.series.length ? (
              <Empty>{c.a && c.b && c.a !== c.b ? `${c.a} 和 ${c.b} 没有同一天都发布过的评级。` : "选两个不同的模型。"}</Empty>
            ) : (
              <div className="grid2">
                <Lines
                  title="每天的一致程度"
                  note={`${c.a} 对 ${c.b}；两边都评上级的股票`}
                  data={c.series.map((s) => ({ x: s.as_of, same: s.same_grade === null ? null : s.same_grade * 100, corr: s.rank_corr === null ? null : s.rank_corr * 100 }))}
                  lines={[
                    { key: "same", name: "同档比例 %" },
                    { key: "corr", name: "名次相关 ×100" },
                  ]}
                />
                <Crosstab c={c} />
              </div>
            )}
          </div>
        )}
      </Load>
    </>
  );
}

function Crosstab({ c }: { c: Compare }) {
  const keys: (Grade | null)[] = [...GRADES, null];
  const n = (x: Grade | null, y: Grade | null) => c.crosstab.find((r) => r.grade_a === x && r.grade_b === y)?.n ?? 0;
  const total = c.crosstab.reduce((s, r) => s + r.n, 0);
  const same = c.crosstab.filter((r) => r.grade_a === r.grade_b && r.grade_a !== null).reduce((s, r) => s + r.n, 0);
  return (
    <div className="panel">
      <div className="panel-head">
        <h2>{c.date} 的交叉表</h2>
        <span className="meta">
          行是 {c.a}，列是 {c.b} · 共 {int(total)} 只，同档 {total ? num((100 * same) / total, 1) : "—"}%
        </span>
      </div>
      <div className="table-wrap">
        <table className="crosstab">
          <thead>
            <tr>
              <th />
              {keys.map((k) => (
                <th key={String(k)}>
                  <GradeTag grade={k} />
                </th>
              ))}
            </tr>
          </thead>
          <tbody>
            {keys.map((x) => (
              <tr key={String(x)}>
                <th>
                  <GradeTag grade={x} />
                </th>
                {keys.map((y) => (
                  <td key={String(y)} className={`num ${x === y && x ? "same" : ""}`}>
                    {n(x, y) || ""}
                  </td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </div>
  );
}
