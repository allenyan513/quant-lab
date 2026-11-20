/** 评级：选产品、模型、日期 → 那一天的全部评级。 */
import { useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { Link } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { GradeDay, GradeDays } from "../api/types";
import { fieldStyle, Load } from "../components/console";
import { GradeCounts, GradesTable } from "../components/GradesTable";
import { HeadAction, PageHead, PageSection, TabStrip } from "../design/public-chrome";
import { Field } from "../design/tool-ui";
import { Empty, Facts, Panel, PanelHead, Segmented } from "../design/ui";
import { day, int, time } from "../lib/format";
import { ROLE_NAME } from "../lib/grades";

/** 评级的三个分页：某一天 / 两个模型对比 / 一只股票。 */
export function GradeTabs() {
  const { pathname } = useLocation();
  const on = pathname.startsWith("/grades/compare") ? "compare" : pathname.startsWith("/tickers") ? "ticker" : "day";
  return (
    <PageSection pad="flush">
      <TabStrip
        items={[
          { key: "day", href: "/grades", label: "某一天", on: on === "day" },
          { key: "compare", href: "/grades/compare", label: "两个模型对比", on: on === "compare" },
          { key: "ticker", href: "/tickers", label: "一只股票", on: on === "ticker" },
        ]}
      />
    </PageSection>
  );
}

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
      <PageHead title="评级" lede="已发布的评级，原样从数据库读" action={<HeadAction href={`/grades/compare${qs({ a: m })}`}>和别的模型对比</HeadAction>} />
      <GradeTabs />
      <PageSection pad="bottom">
        <div className="cx-stack">
          <div className="cx-toolbar">
            <Field label="产品">
              <Segmented
                value={product}
                options={[
                  { key: "grades", label: "长期" },
                  { key: "grades_short", label: "短期" },
                ]}
                onChange={(p) => go(null, null, p)}
              />
            </Field>
            <Field label="模型">
              <select value={m ?? ""} onChange={(e) => go(null, e.target.value)} style={fieldStyle}>
                {(days.data?.models ?? []).map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
            </Field>
            <Field label="日期">
              <select value={d ?? ""} onChange={(e) => go(e.target.value, m)} style={fieldStyle}>
                {(days.data?.days ?? []).map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
            </Field>
          </div>
          <Load q={days}>
            {(ds) =>
              !ds.models.length ? (
                <Panel flush>
                  <Empty>这个产品还没有登记模型。去"模型"页看看。</Empty>
                </Panel>
              ) : !ds.days.length || !m || !d ? (
                <Panel flush>
                  <Empty>{m} 还没有发布过评级。</Empty>
                </Panel>
              ) : (
                <Load q={one} what="评级">
                  {(g) => (
                    <div className="cx-stack">
                      <GradeCounts rows={g.rows} />
                      <Panel flush>
                        <PanelHead title={`${g.head.as_of} · ${g.head.model_version}（${ROLE_NAME[g.head.role] ?? g.head.role}）`} />
                        <Facts
                          rows={[
                            { label: "股票池", value: `${g.head.universe_name ?? "—"} · ${int(g.head.universe_size)} 只` },
                            { label: "数据截止", value: day(g.head.data_through) },
                            { label: "发布", value: `${time(g.head.published_at)} · 第 ${g.head.published_seq} 号` },
                            { label: "代码版本", value: g.head.code_version ?? "—" },
                            { label: "数据版本", value: g.head.data_version ?? "—" },
                            {
                              label: "运行记录",
                              value: (
                                <Link to={`/runs/${g.head.run_id}`} className="c-accent-ink">
                                  {g.head.run_id.slice(0, 8)}
                                </Link>
                              ),
                            },
                          ]}
                        />
                      </Panel>
                      <GradesTable rows={g.rows} csvName={`grades-${g.head.as_of}-${g.head.model_version}`} />
                    </div>
                  )}
                </Load>
              )
            }
          </Load>
        </div>
      </PageSection>
    </>
  );
}
