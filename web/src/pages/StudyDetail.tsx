/** One study: the same conclusion and charts as the backtest detail. */
import { useParams } from "react-router-dom";
import { strategyPath, useProducts } from "../lib/product";
import { useApi } from "../api/hooks";
import type { Study } from "../api/types";
import { Load, RunStatus } from "../components/console";
import { Conclusion, EvaluationCharts } from "../components/Conclusion";
import { HeadAction, PageHead, PageSection } from "../design/public-chrome";
import { Facts, Panel, PanelHead, Pill } from "../design/ui";
import { duration, time } from "../lib/format";
import { params } from "./Backtests";

export default function StudyDetail() {
  const { runId } = useParams();
  const q = useApi<Study>(`/studies/${runId}`);
  const products = useProducts().data?.products ?? [];
  return (
    <Load q={q} what="study">
      {(s) => {
        const r = s.run;
        const x = s.experiment;
        const error = r?.error ?? x?.error;
        const named = r?.name ?? x?.name ?? "";
        const owner = products.find((p) => p.studies.some((prefix) => named.startsWith(prefix)))?.key;
        return (
          <>
            <PageHead title={`Study · ${r?.name ?? x?.name}`} lede={<span className="num">{s.run_id}</span>} action={owner ? <HeadAction href={`${strategyPath(owner)}/research`}>This strategy's research</HeadAction> : <HeadAction href="/factors">Studies not tied to a strategy</HeadAction>} />
            <PageSection pad="bottom">
              <div className="cx-stack">
                <Panel flush>
                  <PanelHead title="This study">
                    <RunStatus status={x?.status ?? r?.status ?? "unknown"} />
                  </PanelHead>
                  <Facts
                    rows={[
                      { label: "Parameters", value: params(r?.params ?? x?.params ?? {}) },
                      { label: "Code version", value: r?.code_version ?? x?.code_version ?? "—" },
                      { label: "Data version", value: r?.data_version ?? x?.data_version ?? "—" },
                      { label: "Started", value: time(r?.started_at ?? x?.started_at) },
                      { label: "Elapsed", value: duration(r?.started_at ?? x?.started_at, r?.finished_at ?? x?.finished_at) },
                    ]}
                  />
                  {error && (
                    <div className="cx-foot">
                      <Pill tone="down">Error</Pill>
                      <span className="c-down">{error}</span>
                    </div>
                  )}
                </Panel>
                <Conclusion s={s.evaluation?.summary ?? x?.summary} trials={s.trials} />
                {s.evaluation && <EvaluationCharts ev={s.evaluation} />}
              </div>
            </PageSection>
          </>
        );
      }}
    </Load>
  );
}
