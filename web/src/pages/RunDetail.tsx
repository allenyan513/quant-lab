/** All fields and the error message of one run record. */
import { useParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Run } from "../api/types";
import { Load, RunStatus } from "../components/console";
import { HeadAction, PageHead, PageSection } from "../design/public-chrome";
import { Facts, Panel, PanelHead } from "../design/ui";
import { duration, time } from "../lib/format";
import { ERROR_KIND, stepName } from "../lib/status";

export default function RunDetail() {
  const { runId } = useParams();
  const q = useApi<Run>(`/runs/${runId}`);
  return (
    <Load q={q} what="run">
      {(r) => (
        <>
          <PageHead
            title={`${stepName(r.product)} · ${r.as_of}${r.model_version === "-" ? "" : ` · ${r.model_version}`}`}
            lede={<span className="num">{r.run_id}</span>}
            action={<HeadAction href="/daily">Back to list</HeadAction>}
          />
          <PageSection pad="bottom">
            <div className="cx-stack">
              <Panel flush>
                <PanelHead title="This run">
                  <RunStatus status={r.status} errorKind={r.error_kind} />
                </PanelHead>
                <Facts
                  rows={[
                    { label: "Step", value: r.product },
                    { label: "Attempt", value: r.attempt },
                    { label: "Started", value: time(r.started_at) },
                    { label: "Finished", value: time(r.finished_at) },
                    { label: "Elapsed", value: duration(r.started_at, r.finished_at) },
                    { label: "Error kind", value: r.error_kind ? `${ERROR_KIND[r.error_kind] ?? r.error_kind} (${r.error_kind})` : "—", num: false },
                    { label: "Data through", value: r.data_through ?? "—" },
                    { label: "Universe", value: r.universe_name ? `${r.universe_name} · ${r.universe_size} stocks` : "—" },
                    { label: "Counts", value: r.counts ? Object.entries(r.counts).map(([k, v]) => `${k} ${v}`).join(" · ") : "—" },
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
