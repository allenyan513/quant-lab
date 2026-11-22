/** 评级（某一天）：选模型、日期 → 那一天的全部评级。模型和日期在分页那一行的右边；"长期 / 短期"只在短期有模型时出现。 */
import type { ReactNode } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { GradeDay, GradeDays } from "../api/types";
import { fieldStyle, InlineField, Load, Tools } from "../components/console";
import { GradeCounts, GradesTable } from "../components/GradesTable";
import { PageHead, PageSection, TabStrip } from "../design/public-chrome";
import { Empty, Panel, Segmented } from "../design/ui";
import { int, time } from "../lib/format";
import { ROLE_NAME } from "../lib/grades";

/** 评级的三个分页：某一天 / 两个模型对比 / 一只股票。right：同一行右边的工具（A2）。 */
export function GradeTabs({ right }: { right?: ReactNode }) {
  const { pathname } = useLocation();
  const on = pathname.startsWith("/grades/compare") ? "compare" : pathname.startsWith("/tickers") ? "ticker" : "day";
  return (
    <PageSection pad="flush">
      <div className="cx-tabrow">
        <TabStrip
          items={[
            { key: "day", href: "/grades", label: "某一天", on: on === "day" },
            { key: "compare", href: "/grades/compare", label: "两个模型对比", on: on === "compare" },
            { key: "ticker", href: "/tickers", label: "一只股票", on: on === "ticker" },
          ]}
        />
        {right && <Tools>{right}</Tools>}
      </div>
    </PageSection>
  );
}

export default function Grades() {
  const { asOf, model } = useParams();
  const [params] = useSearchParams();
  const product = params.get("product") ?? "grades";
  const nav = useNavigate();
  const picked = model ?? params.get("model") ?? undefined; // 只选了模型、还没选日子时，模型在查询参数里
  const days = useApi<GradeDays>(`/grades/days${qs({ product, model: picked })}`);
  const short = useApi<GradeDays>("/grades/days?product=grades_short");
  const m = picked ?? days.data?.model ?? null;
  const d = asOf ?? days.data?.days[0] ?? null;
  const go = (nextDay: string | null, nextModel: string | null, nextProduct = product) =>
    nav(nextDay && nextModel ? `/grades/${nextDay}/${nextModel}${qs({ product: nextProduct === "grades" ? null : nextProduct })}` : `/grades${qs({ product: nextProduct === "grades" ? null : nextProduct, model: nextModel })}`);
  const one = useApi<GradeDay>(m && d ? `/grades/${d}/${encodeURIComponent(m)}${qs({ product })}` : null);
  const hasShort = (short.data?.models.length ?? 0) > 0 || product === "grades_short";

  const tools = (
    <>
      {hasShort && (
        <Segmented
          value={product}
          options={[
            { key: "grades", label: "长期" },
            { key: "grades_short", label: "短期" },
          ]}
          onChange={(p) => go(null, null, p)}
        />
      )}
      <InlineField label="模型">
        <select value={m ?? ""} onChange={(e) => go(null, e.target.value)} style={fieldStyle}>
          {(days.data?.models ?? []).map((v) => (
            <option key={v}>{v}</option>
          ))}
        </select>
      </InlineField>
      <InlineField label="日期">
        <select value={d ?? ""} onChange={(e) => go(e.target.value, m)} style={fieldStyle}>
          {(days.data?.days ?? []).map((v) => (
            <option key={v}>{v}</option>
          ))}
        </select>
      </InlineField>
    </>
  );

  return (
    <>
      <PageHead title="评级" lede="每天发布的评级，按模型和日期查看" />
      <GradeTabs right={tools} />
      <PageSection pad="bottom">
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
                    <div className="cx-stack-sm">
                      <GradeCounts rows={g.rows} />
                      <Meta g={g} />
                    </div>
                    <GradesTable rows={g.rows} csvName={`grades-${g.head.as_of}-${g.head.model_version}`} />
                  </div>
                )}
              </Load>
            )
          }
        </Load>
      </PageSection>
    </>
  );
}

/** 这一天的元信息：一行 meta（A4 / C4），不单独占一个面板。 */
function Meta({ g }: { g: GradeDay }) {
  const h = g.head;
  return (
    <p className="cx-meta">
      <span>
        {h.model_version}（{ROLE_NAME[h.role] ?? h.role}）
      </span>
      <span>
        股票池 <b>{h.universe_name ?? "—"}</b> · {int(h.universe_size)} 只
      </span>
      <span>
        数据截止 <b>{h.data_through?.slice(5) ?? "—"}</b>
      </span>
      <span>
        第 <b>{h.published_seq}</b> 号 · {time(h.published_at, false)} 发布
      </span>
      <span>
        代码 <b>{h.code_version ?? "—"}</b>
      </span>
      <span title={h.data_version ?? undefined}>
        数据 <b>…{h.data_version?.slice(-6) ?? "—"}</b>
      </span>
      <Link to={`/runs/${h.run_id}`} className="c-accent-ink">
        运行记录 →
      </Link>
    </p>
  );
}
