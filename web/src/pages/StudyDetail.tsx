/** 一次研究：和回测详情同样的结论卡片和图。 */
import { Link, useParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Study } from "../api/types";
import { Conclusion, EvaluationCharts } from "../components/Conclusion";
import { Load } from "../components/states";
import { KV, PageHead, RunStatus } from "../components/ui";
import { duration, time } from "../lib/format";
import { params } from "./Backtests";

export default function StudyDetail() {
  const { runId } = useParams();
  const q = useApi<Study>(`/studies/${runId}`);
  return (
    <Load q={q} rows={10}>
      {(s) => {
        const r = s.run;
        const x = s.experiment;
        return (
          <>
            <PageHead title={`研究 · ${r?.name ?? x?.name}`} sub={<span className="num">{s.run_id}</span>}>
              <Link to="/research">← 研究</Link>
            </PageHead>
            <div className="stack">
              <div className="panel">
                <KV
                  items={[
                    ["状态", <RunStatus status={x?.status ?? r?.status ?? "unknown"} />],
                    ["参数", <code>{params(r?.params ?? x?.params ?? {})}</code>],
                    ["代码版本", <span className="num">{r?.code_version ?? x?.code_version}</span>],
                    ["数据版本", <span className="num">{r?.data_version ?? x?.data_version ?? "—"}</span>],
                    ["开始", time(r?.started_at ?? x?.started_at)],
                    ["用时", duration(r?.started_at ?? x?.started_at, r?.finished_at ?? x?.finished_at)],
                  ]}
                />
                {(r?.error || x?.error) && <div className="alert block" style={{ marginTop: 12 }}>{r?.error ?? x?.error}</div>}
              </div>
              <Conclusion s={s.evaluation?.summary ?? x?.summary} trials={s.trials} />
              {s.evaluation && <EvaluationCharts ev={s.evaluation} />}
            </div>
          </>
        );
      }}
    </Load>
  );
}
