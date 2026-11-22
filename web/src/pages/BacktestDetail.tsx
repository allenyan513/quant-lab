/** 一次回测：头部、结论、图、某个评级日的评级表、日志。还没跑完时每 5 秒刷新。 */
import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Backtest, Charts, Evaluation, Log, Payload } from "../api/types";
import { Lines } from "../charts";
import { CodeLines, ErrorBox, fieldStyle, Load, RunStatus } from "../components/console";
import { Conclusion, EvaluationCharts } from "../components/Conclusion";
import { GradeCounts, GradesTable } from "../components/GradesTable";
import { HeadAction, PageHead, PageSection } from "../design/public-chrome";
import { Chip, Facts, Loading, Panel, PanelHead, Pill } from "../design/ui";
import { duration, time } from "../lib/format";
import { params } from "./Backtests";
import { useBase } from "../lib/product";

const DONE = ["completed", "failed"];

export default function BacktestDetail() {
  const base = useBase();
  const { runId } = useParams();
  const [done, setDone] = useState(false);
  const q = useApi<Backtest>(`/backtests/${runId}`, { refresh: done ? 0 : 5 });
  const status = q.data?.experiment?.status ?? q.data?.run?.status;
  useEffect(() => setDone(!!status && DONE.includes(status)), [status]);
  return (
    <Load q={q} what="回测">
      {(b) => {
        const name = b.run?.name ?? b.experiment?.name;
        return (
          <>
            <PageHead title={`回测 · ${name}`} lede={<span className="num">{b.run_id}</span>} action={<HeadAction href={`${base}/backtests/new?project=${name}`}>用同一个策略再建一个</HeadAction>} />
            <PageSection pad="bottom">
              <div className="cx-stack">
                <Head b={b} />
                {done && <Conclusion s={b.summary} trials={b.trials} />}
                {done && b.has_evaluation && <Evals runId={b.run_id} />}
                {done && <AlgoCharts runId={b.run_id} />}
                {b.grade_days.length > 0 && <GradeDay runId={b.run_id} days={b.grade_days} />}
                {b.has_log && <LogPanel runId={b.run_id} live={!done} />}
              </div>
            </PageSection>
          </>
        );
      }}
    </Load>
  );
}

function Head({ b }: { b: Backtest }) {
  const r = b.run;
  const x = b.experiment;
  const status = x?.status ?? r?.status ?? "queued";
  const error = r?.error ?? x?.error;
  return (
    <Panel flush>
      <PanelHead title="这次回测" note={!r ? "任务还没开始写运行目录（排队中）" : undefined}>
        <RunStatus status={status} />
      </PanelHead>
      <Facts
        rows={[
          { label: "参数", value: params(r?.params ?? x?.params ?? {}) },
          { label: "起止", value: r ? `${r.start} → ${r.end}` : "—" },
          { label: "代码版本", value: r?.code_version ?? x?.code_version ?? "—" },
          { label: "数据版本", value: r?.data_version ?? x?.data_version ?? "—" },
          { label: "在哪跑", value: r?.where ?? x?.place ?? "—", num: false },
          { label: "开始", value: time(r?.started_at ?? x?.started_at) },
          { label: "用时", value: duration(r?.started_at ?? x?.started_at, r?.finished_at ?? x?.finished_at) },
          { label: "引擎的统计", value: r?.statistics ? Object.entries(r.statistics).map(([k, v]) => `${k} ${v}`).join(" · ") : "—", num: false },
        ]}
      />
      {error && (
        <div className="cx-foot">
          <Pill tone="down">出错了</Pill>
          <span className="c-down">{error}</span>
        </div>
      )}
    </Panel>
  );
}

function Evals({ runId }: { runId: string }) {
  const q = useApi<Evaluation>(`/backtests/${runId}/evaluation`);
  return <Load q={q} what="评估">{(ev) => <EvaluationCharts ev={ev} />}</Load>;
}

function AlgoCharts({ runId }: { runId: string }) {
  const q = useApi<Charts>(`/backtests/${runId}/charts`);
  if (!q.data || !Object.keys(q.data.charts).length) return null;
  return (
    <div className="cx-cols-2 grid-2">
      {Object.entries(q.data.charts).map(([name, series]) => {
        const rows = new Map<string, Record<string, unknown>>();
        for (const [s, points] of Object.entries(series)) for (const [d, v] of points) rows.set(d, { ...(rows.get(d) ?? { x: d }), [s]: v });
        return <Lines key={name} title={`算法画的：${name}`} data={[...rows.values()]} lines={Object.keys(series).map((s) => ({ key: s, name: s }))} size="sm" />;
      })}
    </div>
  );
}

function GradeDay({ runId, days }: { runId: string; days: string[] }) {
  const [d, setD] = useState(days[days.length - 1]);
  const q = useApi<Payload>(`/backtests/${runId}/grades/${d}`);
  return (
    <div className="cx-stack">
      <Panel flush>
        <PanelHead title="评级日的评级" note={`${days.length} 个评级日`}>
          <select value={d} onChange={(e) => setD(e.target.value)} style={fieldStyle}>
            {[...days].reverse().map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
        </PanelHead>
      </Panel>
      <Load q={q} what="评级">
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
    <Panel flush>
      <PanelHead
        title="日志"
        note={q.data && (q.data.lines.length < q.data.total ? `最后 ${q.data.lines.length} 行 / 共 ${q.data.total} 行` : `共 ${q.data.total} 行`)}
      >
        {q.data && q.data.lines.length < q.data.total && <Chip onClick={() => setAll(true)}>看全部</Chip>}
      </PanelHead>
      {q.error ? (
        <ErrorBox error={q.error} retry={q.reload} />
      ) : !q.data ? (
        <Loading what="日志" />
      ) : (
        <CodeLines lines={q.data.lines} first={q.data.total - q.data.lines.length + 1} error={(l) => l.includes("[ERROR]")} />
      )}
    </Panel>
  );
}
