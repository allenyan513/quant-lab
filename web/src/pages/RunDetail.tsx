/** 一条运行记录的全部字段和错误信息。 */
import { Link, useParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Run } from "../api/types";
import { Load } from "../components/states";
import { KV, PageHead, RunStatus } from "../components/ui";
import { duration, time } from "../lib/format";
import { ERROR_KIND, PRODUCT_NAME, ROLE_NAME } from "../lib/grades";

export default function RunDetail() {
  const { runId } = useParams();
  const q = useApi<Run>(`/runs/${runId}`);
  return (
    <Load q={q} rows={10}>
      {(r) => (
        <>
          <PageHead title={`${PRODUCT_NAME[r.product] ?? r.product} · ${r.as_of} · ${r.model_version}`} sub={<span className="num">{r.run_id}</span>}>
            <Link to={`/runs${qs({ product: r.product, model: r.model_version === "-" ? undefined : r.model_version })}`}>← 回到列表</Link>
            {r.published_seq !== null && <Link to={`/grades/${r.as_of}/${r.model_version}`}>看这次发布的评级 →</Link>}
          </PageHead>
          <div className="stack">
            <div className="panel">
              <KV
                items={[
                  ["状态", <RunStatus status={r.status} errorKind={r.error_kind} published={r.published_seq !== null} />],
                  ["角色", ROLE_NAME[r.role] ?? r.role],
                  ["第几次尝试", r.attempt],
                  ["开始", time(r.started_at)],
                  ["结束", time(r.finished_at)],
                  ["用时", duration(r.started_at, r.finished_at)],
                  ["失败种类", r.error_kind ? `${ERROR_KIND[r.error_kind] ?? r.error_kind}（${r.error_kind}）` : "—"],
                  ["数据截止", r.data_through],
                  ["股票池", r.universe_name ? `${r.universe_name} · ${r.universe_size} 只` : "—"],
                  ["各档数量", r.counts ? Object.entries(r.counts).map(([k, v]) => `${k} ${v}`).join(" · ") : "—"],
                  ["发布", r.published_seq !== null ? `第 ${r.published_seq} 号 · ${time(r.published_at)}` : "—"],
                  ["内容哈希", <span className="num">{r.payload_hash ?? "—"}</span>],
                  ["代码版本", <span className="num">{r.code_version ?? "—"}</span>],
                  ["数据版本", <span className="num">{r.data_version ?? "—"}</span>],
                  ["执行名", <span className="num">{r.execution ?? "—"}</span>],
                  ...(r.backtest_id ? ([["QC 回测号（旧记录）", <span className="num">{r.qc_project_id} / {r.backtest_id}</span>]] as [string, React.ReactNode][]) : []),
                ]}
              />
            </div>
            {r.error && (
              <div className="panel">
                <h2>错误信息</h2>
                <pre className="code" style={{ padding: 12, whiteSpace: "pre-wrap" }}>
                  {r.error}
                </pre>
              </div>
            )}
          </div>
        </>
      )}
    </Load>
  );
}
