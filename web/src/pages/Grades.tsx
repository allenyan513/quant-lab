/** 评级：选产品、模型、日期 → 那一天的全部评级。 */
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { GradeDay, GradeDays } from "../api/types";
import { GradeCounts, GradesTable } from "../components/GradesTable";
import { Empty, Load } from "../components/states";
import { KV, PageHead, Seg, Tabs } from "../components/ui";
import { day, int, time } from "../lib/format";
import { ROLE_NAME } from "../lib/grades";

export const GRADE_TABS = [
  { to: "/grades", label: "某一天", end: false },
  { to: "/grades/compare", label: "两个模型对比" },
  { to: "/tickers", label: "一只股票", end: false },
];

export default function Grades() {
  const { asOf, model } = useParams();
  const [params] = useSearchParams();
  const product = params.get("product") ?? "grades";
  const nav = useNavigate();
  const days = useApi<GradeDays>(`/grades/days${qs({ product, model })}`);
  const m = model ?? days.data?.model ?? null;
  const d = asOf ?? days.data?.days[0] ?? null;
  const go = (nextDay: string | null, nextModel: string | null, nextProduct = product) =>
    nav(nextDay && nextModel ? `/grades/${nextDay}/${nextModel}${qs({ product: nextProduct === "grades" ? null : nextProduct })}` : `/grades${qs({ product: nextProduct })}`);
  const one = useApi<GradeDay>(m && d ? `/grades/${d}/${encodeURIComponent(m)}${qs({ product })}` : null);

  return (
    <>
      <PageHead title="评级" sub="已发布的评级，原样从数据库读" />
      <Tabs items={GRADE_TABS.map((t) => (t.to === "/grades" ? { ...t, end: false } : t))} />
      <div className="toolbar">
        <Seg
          value={product}
          options={[
            { value: "grades", label: "长期" },
            { value: "grades_short", label: "短期" },
          ]}
          onChange={(p) => go(null, null, p)}
        />
        <label className="field">
          模型
          <select value={m ?? ""} onChange={(e) => go(null, e.target.value)}>
            {(days.data?.models ?? []).map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </label>
        <label className="field">
          日期
          <select value={d ?? ""} onChange={(e) => go(e.target.value, m)}>
            {(days.data?.days ?? []).map((v) => (
              <option key={v}>{v}</option>
            ))}
          </select>
        </label>
      </div>
      <Load q={days}>
        {(ds) =>
          !ds.models.length ? (
            <Empty>这个产品还没有登记模型。去"模型"页看看。</Empty>
          ) : !ds.days.length || !m || !d ? (
            <Empty>{m} 还没有发布过评级。</Empty>
          ) : (
            <Load q={one} rows={10}>
              {(g) => (
                <div className="stack">
                  <div className="panel">
                    <div className="panel-head">
                      <h2>
                        {g.head.as_of} · {g.head.model_version}（{ROLE_NAME[g.head.role] ?? g.head.role}）
                      </h2>
                      <Link to={`/grades/compare${qs({ a: g.head.model_version })}`}>和别的模型对比 →</Link>
                    </div>
                    <GradeCounts rows={g.rows} />
                    <div style={{ marginTop: 12 }}>
                      <KV
                        items={[
                          ["股票池", `${g.head.universe_name ?? "—"} · ${int(g.head.universe_size)} 只`],
                          ["数据截止", day(g.head.data_through)],
                          ["发布", `${time(g.head.published_at)} · 第 ${g.head.published_seq} 号`],
                          ["版本", <span className="num">代码 {g.head.code_version ?? "—"} · 数据 {g.head.data_version ?? "—"}</span>],
                          ["运行记录", <Link to={`/runs/${g.head.run_id}`} className="num">{g.head.run_id.slice(0, 8)}</Link>],
                        ]}
                      />
                    </div>
                  </div>
                  <GradesTable rows={g.rows} csvName={`grades-${g.head.as_of}-${g.head.model_version}`} />
                </div>
              )}
            </Load>
          )
        }
      </Load>
    </>
  );
}
