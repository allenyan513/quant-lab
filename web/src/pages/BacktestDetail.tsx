/** 一次回测：头部、结论卡片、图、某个评级日的评级表、日志。还没跑完时每 5 秒刷新。 */
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Backtest, Charts, Evaluation, Log, Payload } from "../api/types";
import { Lines } from "../charts";
import { Conclusion, EvaluationCharts } from "../components/Conclusion";
import { GradeCounts, GradesTable } from "../components/GradesTable";
import { ErrorBox, Load, Skeleton } from "../components/states";
import { KV, PageHead, RunStatus } from "../components/ui";
import { duration, time } from "../lib/format";
import { params } from "./Backtests";

const DONE = ["completed", "failed"];

export default function BacktestDetail() {
  const { runId } = useParams();
  const [done, setDone] = useState(false);
  const q = useApi<Backtest>(`/backtests/${runId}`, { refresh: done ? 0 : 5 });
  const status = q.data?.experiment?.status ?? q.data?.run?.status;
  useEffect(() => setDone(!!status && DONE.includes(status)), [status]);
  return (
    <Load q={q} rows={10}>
      {(b) => (
        <>
          <PageHead title={`回测 · ${b.run?.name ?? b.experiment?.name}`} sub={<span className="num">{b.run_id}</span>}>
            <Link to="/backtests">← 回测列表</Link>
            <Link to={`/backtests/new?project=${b.run?.name ?? b.experiment?.name}`}>用同一个策略再建一个</Link>
          </PageHead>
          <div className="stack">
            <Head b={b} />
            {done && <Conclusion s={b.summary} trials={b.trials} />}
            {done && b.has_evaluation && <Evals runId={b.run_id} />}
            {done && <AlgoCharts runId={b.run_id} />}
            {b.grade_days.length > 0 && <GradeDay runId={b.run_id} days={b.grade_days} />}
            {b.has_log && <LogPanel runId={b.run_id} live={!done} />}
          </div>
        </>
      )}
    </Load>
  );
}

function Head({ b }: { b: Backtest }) {
  const r = b.run;
  const x = b.experiment;
  const status = x?.status ?? r?.status ?? "queued";
  return (
    <div className="panel">
      <KV
        items={[
          ["状态", <RunStatus status={status} />],
          ["参数", <code>{params(r?.params ?? x?.params ?? {})}</code>],
          ["起止", r ? `${r.start} → ${r.end}` : "—"],
          ["代码版本", <span className="num">{r?.code_version ?? x?.code_version}</span>],
          ["数据版本", <span className="num">{r?.data_version ?? x?.data_version ?? "—"}</span>],
          ["在哪跑", r?.where ?? x?.place],
          ["开始", time(r?.started_at ?? x?.started_at)],
          ["用时", duration(r?.started_at ?? x?.started_at, r?.finished_at ?? x?.finished_at)],
          ["引擎的统计", r?.statistics ? Object.entries(r.statistics).map(([k, v]) => `${k} ${v}`).join(" · ") : "—"],
        ]}
      />
      {(r?.error || x?.error) && <div className="alert block" style={{ marginTop: 12 }}>{r?.error ?? x?.error}</div>}
      {!r && <div className="meta" style={{ marginTop: 12 }}>任务还没开始写运行目录（排队中）。</div>}
    </div>
  );
}

function Evals({ runId }: { runId: string }) {
  const q = useApi<Evaluation>(`/backtests/${runId}/evaluation`);
  return <Load q={q}>{(ev) => <EvaluationCharts ev={ev} />}</Load>;
}

function AlgoCharts({ runId }: { runId: string }) {
  const q = useApi<Charts>(`/backtests/${runId}/charts`);
  if (!q.data || !Object.keys(q.data.charts).length) return null;
  return (
    <div className="grid2">
      {Object.entries(q.data.charts).map(([name, series]) => {
        const rows = new Map<string, Record<string, unknown>>();
        for (const [s, points] of Object.entries(series)) for (const [d, v] of points) rows.set(d, { ...(rows.get(d) ?? { x: d }), [s]: v });
        return <Lines key={name} title={`算法画的：${name}`} data={[...rows.values()]} lines={Object.keys(series).map((s) => ({ key: s, name: s }))} size="small" />;
      })}
    </div>
  );
}

function GradeDay({ runId, days }: { runId: string; days: string[] }) {
  const [d, setD] = useState(days[days.length - 1]);
  const q = useApi<Payload>(`/backtests/${runId}/grades/${d}`);
  return (
    <div className="stack">
      <div className="panel-head">
        <h2>评级日的评级</h2>
        <select value={d} onChange={(e) => setD(e.target.value)}>
          {[...days].reverse().map((x) => (
            <option key={x}>{x}</option>
          ))}
        </select>
      </div>
      <Load q={q}>
        {(p) => (
          <>
            <GradeCounts rows={p.grades} />
            <GradesTable rows={p.grades} csvName={`backtest-${runId}-${d}`} linkTickers={false} />
          </>
        )}
      </Load>
    </div>
  );
}

function LogPanel({ runId, live }: { runId: string; live: boolean }) {
  const [all, setAll] = useState(false);
  const q = useApi<Log>(`/backtests/${runId}/log?tail=${all ? 200000 : 500}`, { refresh: live ? 5 : 0 });
  return (
    <div className="panel">
      <div className="panel-head">
        <h2>日志</h2>
        {q.data && (
          <span className="inline meta">
            {q.data.lines.length < q.data.total ? `最后 ${q.data.lines.length} 行 / 共 ${q.data.total} 行` : `共 ${q.data.total} 行`}
            {q.data.lines.length < q.data.total && (
              <button className="small" onClick={() => setAll(true)}>
                看全部
              </button>
            )}
          </span>
        )}
      </div>
      {q.error ? (
        <ErrorBox error={q.error} retry={q.reload} />
      ) : !q.data ? (
        <Skeleton />
      ) : (
        <div className="code log" style={{ padding: "8px 0" }}>
          <table>
            <tbody>
              {q.data.lines.map((l, i) => (
                <tr key={i}>
                  <td className="ln">{q.data!.total - q.data!.lines.length + i + 1}</td>
                  <td className={l.includes("[ERROR]") ? "ERROR" : ""}>{l}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
