/** 一条运行记录的全部字段和错误信息。 */
import { useParams } from "react-router-dom";
import { strategyPath } from "../lib/product";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Run } from "../api/types";
import { Load, RunStatus } from "../components/console";
import { HeadAction, PageHead, PageSection } from "../design/public-chrome";
import { Facts, Panel, PanelHead } from "../design/ui";
import { duration, time } from "../lib/format";
import { ERROR_KIND, PRODUCT_NAME, ROLE_NAME } from "../lib/grades";

export default function RunDetail() {
  const { runId } = useParams();
  const q = useApi<Run>(`/runs/${runId}`);
  return (
    <Load q={q} what="运行记录">
      {(r) => (
        <>
          <PageHead
            title={`${PRODUCT_NAME[r.product] ?? r.product} · ${r.as_of} · ${r.model_version}`}
            lede={<span className="num">{r.run_id}</span>}
            action={
              r.published_seq !== null ? (
                <HeadAction href={`${strategyPath(r.product)}/grades/${r.as_of}/${encodeURIComponent(r.model_version)}`}>看这次发布的评级</HeadAction>
              ) : (
                <HeadAction href={`/daily${qs({ product: r.product, model: r.model_version === "-" ? undefined : r.model_version })}`}>回到列表</HeadAction>
              )
            }
          />
          <PageSection pad="bottom">
            <div className="cx-stack">
              <Panel flush>
                <PanelHead title="这次运行">
                  <RunStatus status={r.status} errorKind={r.error_kind} published={r.published_seq !== null} />
                </PanelHead>
                <Facts
                  rows={[
                    { label: "角色", value: ROLE_NAME[r.role] ?? r.role, num: false },
                    { label: "第几次尝试", value: r.attempt },
                    { label: "开始", value: time(r.started_at) },
                    { label: "结束", value: time(r.finished_at) },
                    { label: "用时", value: duration(r.started_at, r.finished_at) },
                    { label: "失败种类", value: r.error_kind ? `${ERROR_KIND[r.error_kind] ?? r.error_kind}（${r.error_kind}）` : "—", num: false },
                    { label: "数据截止", value: r.data_through ?? "—" },
                    { label: "股票池", value: r.universe_name ? `${r.universe_name} · ${r.universe_size} 只` : "—" },
                    { label: "各档数量", value: r.counts ? Object.entries(r.counts).map(([k, v]) => `${k} ${v}`).join(" · ") : "—" },
                    { label: "发布", value: r.published_seq !== null ? `第 ${r.published_seq} 号 · ${time(r.published_at)}` : "—" },
                    { label: "内容哈希", value: r.payload_hash ?? "—" },
                    { label: "代码版本", value: r.code_version ?? "—" },
                    { label: "数据版本", value: r.data_version ?? "—" },
                    { label: "执行名", value: r.execution ?? "—" },
                    ...(r.backtest_id ? [{ label: "QC 回测号（旧记录）", value: `${r.qc_project_id} / ${r.backtest_id}` }] : []),
                  ]}
                />
              </Panel>
              {r.error && (
                <Panel flush>
                  <PanelHead title="错误信息" />
                  <pre className="cx-code cx-pre">{r.error}</pre>
                </Panel>
              )}
            </div>
          </PageSection>
        </>
      )}
    </Load>
  );
}
