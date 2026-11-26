/** All fields and the error message of one run record. */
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
    <Load q={q} what="run">
      {(r) => (
        <>
          <PageHead
            title={`${PRODUCT_NAME[r.product] ?? r.product} · ${r.as_of} · ${r.model_version}`}
            lede={<span className="num">{r.run_id}</span>}
            action={
              r.published_seq !== null ? (
                <HeadAction href={`${strategyPath(r.product)}/grades/${r.as_of}/${encodeURIComponent(r.model_version)}`}>Grades from this run</HeadAction>
              ) : (
                <HeadAction href={`/daily${qs({ product: r.product, model: r.model_version === "-" ? undefined : r.model_version })}`}>Back to list</HeadAction>
              )
            }
          />
          <PageSection pad="bottom">
            <div className="cx-stack">
              <Panel flush>
                <PanelHead title="This run">
                  <RunStatus status={r.status} errorKind={r.error_kind} published={r.published_seq !== null} />
                </PanelHead>
                <Facts
                  rows={[
                    { label: "Role", value: ROLE_NAME[r.role] ?? r.role, num: false },
                    { label: "Attempt", value: r.attempt },
                    { label: "Started", value: time(r.started_at) },
                    { label: "Finished", value: time(r.finished_at) },
                    { label: "Elapsed", value: duration(r.started_at, r.finished_at) },
                    { label: "Error kind", value: r.error_kind ? `${ERROR_KIND[r.error_kind] ?? r.error_kind} (${r.error_kind})` : "—", num: false },
                    { label: "Data through", value: r.data_through ?? "—" },
                    { label: "Universe", value: r.universe_name ? `${r.universe_name} · ${r.universe_size} stocks` : "—" },
                    { label: "Count per grade", value: r.counts ? Object.entries(r.counts).map(([k, v]) => `${k} ${v}`).join(" · ") : "—" },
                    { label: "Published", value: r.published_seq !== null ? `No. ${r.published_seq} · ${time(r.published_at)}` : "—" },
                    { label: "Payload hash", value: r.payload_hash ?? "—" },
                    { label: "Code version", value: r.code_version ?? "—" },
                    { label: "Data version", value: r.data_version ?? "—" },
                    { label: "Execution", value: r.execution ?? "—" },
                    ...(r.backtest_id ? [{ label: "QC backtest ID (old record)", value: `${r.qc_project_id} / ${r.backtest_id}` }] : []),
                  ]}
                />
              </Panel>
              {r.error && (
                <Panel flush>
                  <PanelHead title="Error" />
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
