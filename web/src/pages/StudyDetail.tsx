/** 一次研究：和回测详情同样的结论和图。 */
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
    <Load q={q} what="研究">
      {(s) => {
        const r = s.run;
        const x = s.experiment;
        const error = r?.error ?? x?.error;
        const named = r?.name ?? x?.name ?? "";
        const owner = products.find((p) => p.studies.some((prefix) => named.startsWith(prefix)))?.key;
        return (
          <>
            <PageHead title={`研究 · ${r?.name ?? x?.name}`} lede={<span className="num">{s.run_id}</span>} action={owner ? <HeadAction href={`${strategyPath(owner)}/research`}>这个策略的研究</HeadAction> : <HeadAction href="/factors">没归到策略的研究</HeadAction>} />
            <PageSection pad="bottom">
              <div className="cx-stack">
                <Panel flush>
                  <PanelHead title="这次研究">
                    <RunStatus status={x?.status ?? r?.status ?? "unknown"} />
                  </PanelHead>
                  <Facts
                    rows={[
                      { label: "参数", value: params(r?.params ?? x?.params ?? {}) },
                      { label: "代码版本", value: r?.code_version ?? x?.code_version ?? "—" },
                      { label: "数据版本", value: r?.data_version ?? x?.data_version ?? "—" },
                      { label: "开始", value: time(r?.started_at ?? x?.started_at) },
                      { label: "用时", value: duration(r?.started_at ?? x?.started_at, r?.finished_at ?? x?.finished_at) },
                    ]}
                  />
                  {error && (
                    <div className="cx-foot">
                      <Pill tone="down">出错了</Pill>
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
