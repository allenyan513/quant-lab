/** 两个模型的对比：每天的同档比例和名次相关；选一天看 5 × 5 的交叉表。 */
import { useNavigate, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Compare, Grade } from "../api/types";
import { Lines } from "../charts";
import { fieldStyle, Load } from "../components/console";
import { GradeBadge } from "../design/grade-badge";
import { PageHead, PageSection } from "../design/public-chrome";
import { Field } from "../design/tool-ui";
import { Empty, Panel, PanelHead, Td, Th } from "../design/ui";
import { int, num } from "../lib/format";
import { GRADES } from "../lib/grades";
import { GradeTabs } from "./Grades";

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
      <PageHead title="评级" lede="两个模型在同一天的评级差多少" />
      <GradeTabs />
      <PageSection pad="bottom">
        <Load q={q}>
          {(c) => (
            <div className="cx-stack">
              <div className="cx-toolbar">
                {(["a", "b"] as const).map((k) => (
                  <Field key={k} label={`模型 ${k.toUpperCase()}`}>
                    <select value={c[k] ?? ""} onChange={(e) => set(k, e.target.value)} style={fieldStyle}>
                      {c.models.map((m) => (
                        <option key={m}>{m}</option>
                      ))}
                    </select>
                  </Field>
                ))}
                <Field label="交叉表的日期">
                  <select value={c.date ?? ""} onChange={(e) => set("date", e.target.value)} style={fieldStyle}>
                    {[...c.series].reverse().map((s) => (
                      <option key={s.as_of}>{s.as_of}</option>
                    ))}
                  </select>
                </Field>
              </div>
              {!c.series.length ? (
                <Panel flush>
                  <Empty>{c.a && c.b && c.a !== c.b ? `${c.a} 和 ${c.b} 没有同一天都发布过的评级。` : "选两个不同的模型。"}</Empty>
                </Panel>
              ) : (
                <div className="cx-cols-2 grid-2">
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
      </PageSection>
    </>
  );
}

function Crosstab({ c }: { c: Compare }) {
  const keys: (Grade | null)[] = [...GRADES, null];
  const n = (x: Grade | null, y: Grade | null) => c.crosstab.find((r) => r.grade_a === x && r.grade_b === y)?.n ?? 0;
  const total = c.crosstab.reduce((s, r) => s + r.n, 0);
  const same = c.crosstab.filter((r) => r.grade_a === r.grade_b && r.grade_a !== null).reduce((s, r) => s + r.n, 0);
  return (
    <Panel flush>
      <PanelHead title={`${c.date} 的交叉表`} note={`行是 ${c.a}，列是 ${c.b} · 共 ${int(total)} 只，同档 ${total ? num((100 * same) / total, 1) : "—"}%`} />
      <div className="x-scroll">
        <table>
          <thead>
            <tr>
              <Th />
              {keys.map((k) => (
                <Th key={String(k)} align="right">
                  <GradeBadge grades={[k]} ticker={c.b ?? ""} />
                </Th>
              ))}
            </tr>
          </thead>
          <tbody>
            {keys.map((x) => (
              <tr key={String(x)}>
                <Td>
                  <GradeBadge grades={[x]} ticker={c.a ?? ""} />
                </Td>
                {keys.map((y) => (
                  <Td key={String(y)} num className={x === y && x ? "fw7" : undefined} color={x === y && x ? "var(--text)" : "var(--text-2)"}>
                    {n(x, y) || ""}
                  </Td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
