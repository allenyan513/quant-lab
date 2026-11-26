/** One backtest: header, conclusion, charts, grade table for a grade date, log. Refreshes every 5 seconds until it finishes. */
import { useEffect, useState } from "react";
import { useParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Backtest, Charts, Evaluation, InsightDay, InsightRow, Log } from "../api/types";
import { Lines } from "../charts";
import { CodeLines, DataTable, ErrorBox, fieldStyle, Load, RunStatus } from "../components/console";
import { Conclusion, EvaluationCharts } from "../components/Conclusion";
import { PageHead, PageSection } from "../design/public-chrome";
import { Chip, Facts, Loading, Panel, PanelHead, Pill } from "../design/ui";
import { duration, int, num, time } from "../lib/format";
import { params } from "./Backtests";

const DONE = ["completed", "failed"];

export default function BacktestDetail() {
  const { runId } = useParams();
  const [done, setDone] = useState(false);
  const q = useApi<Backtest>(`/backtests/${runId}`, { refresh: done ? 0 : 5 });
  const status = q.data?.experiment?.status ?? q.data?.run?.status;
  useEffect(() => setDone(!!status && DONE.includes(status)), [status]);
  return (
    <Load q={q} what="backtest">
      {(b) => {
        const name = b.run?.name ?? b.experiment?.name;
        return (
          <>
            <PageHead title={`Backtest · ${name}`} lede={<span className="num">{b.run_id}</span>} />
            <PageSection pad="bottom">
              <div className="cx-stack">
                <Head b={b} />
                {done && <Conclusion s={b.summary} trials={b.trials} />}
                {done && b.has_evaluation && <Evals runId={b.run_id} />}
                {done && <AlgoCharts runId={b.run_id} />}
                {b.insight_days.length > 0 && <InsightDayPanel runId={b.run_id} days={b.insight_days} />}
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
      <PanelHead title="This backtest" note={!r ? "The job has not started writing its run folder yet (queued)" : undefined}>
        <RunStatus status={status} />
      </PanelHead>
      <Facts
        rows={[
          { label: "Parameters", value: params(r?.params ?? x?.params ?? {}) },
          { label: "Period", value: r ? `${r.start} → ${r.end}` : "—" },
          { label: "Code version", value: r?.code_version ?? x?.code_version ?? "—" },
          { label: "Data version", value: r?.data_version ?? x?.data_version ?? "—" },
          { label: "Ran on", value: r?.where ?? x?.place ?? "—", num: false },
          { label: "Started", value: time(r?.started_at ?? x?.started_at) },
          { label: "Elapsed", value: duration(r?.started_at ?? x?.started_at, r?.finished_at ?? x?.finished_at) },
          { label: "Engine statistics", value: r?.statistics ? Object.entries(r.statistics).map(([k, v]) => `${k} ${v}`).join(" · ") : "—", num: false },
        ]}
      />
      {error && (
        <div className="cx-foot">
          <Pill tone="down">Error</Pill>
          <span className="c-down">{error}</span>
        </div>
      )}
    </Panel>
  );
}

function Evals({ runId }: { runId: string }) {
  const q = useApi<Evaluation>(`/backtests/${runId}/evaluation`);
  return <Load q={q} what="evaluation">{(ev) => <EvaluationCharts ev={ev} />}</Load>;
}

function AlgoCharts({ runId }: { runId: string }) {
  const q = useApi<Charts>(`/backtests/${runId}/charts`);
  if (!q.data || !Object.keys(q.data.charts).length) return null;
  return (
    <div className="cx-cols-2 grid-2">
      {Object.entries(q.data.charts).map(([name, series]) => {
        const rows = new Map<string, Record<string, unknown>>();
        for (const [s, points] of Object.entries(series)) for (const [d, v] of points) rows.set(d, { ...(rows.get(d) ?? { x: d }), [s]: v });
        return <Lines key={name} title={`From the algorithm: ${name}`} data={[...rows.values()]} lines={Object.keys(series).map((s) => ({ key: s, name: s }))} size="sm" />;
      })}
    </div>
  );
}

const DIRECTION: Record<InsightRow["direction"], { label: string; tone: "up" | "down" | "muted" }> = {
  up: { label: "Up", tone: "up" },
  down: { label: "Down", tone: "down" },
  flat: { label: "Flat", tone: "muted" },
};

/** Views issued on one day (the engine's insights/<date>.json): ranking strategies sorted by score (magnitude) from high to low. */
function InsightDayPanel({ runId, days }: { runId: string; days: string[] }) {
  const [d, setD] = useState(days[days.length - 1]);
  const q = useApi<InsightDay>(`/backtests/${runId}/insights/${d}`);
  return (
    <div className="cx-stack">
      <Panel flush>
        <PanelHead title="Daily insights" note={`Insights on ${days.length} days`}>
          <select value={d} onChange={(e) => setD(e.target.value)} style={fieldStyle}>
            {[...days].reverse().map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
        </PanelHead>
      </Panel>
      <Load q={q} what="insights">
        {(p) => (
          <DataTable
            rows={p.insights}
            rowKey={(r, i) => `${r.sid ?? r.symbol}-${i}`}
            sort={{ key: "magnitude", desc: true }}
            scroll
            head={<span className="num">Data through {p.data_through ?? "—"} · {int(p.insights.length)} insights</span>}
            cols={[
              { key: "symbol", title: "Symbol", render: (r) => <span className="num">{r.symbol}</span> },
              { key: "direction", title: "Insight", render: (r) => <Pill tone={DIRECTION[r.direction].tone}>{DIRECTION[r.direction].label}</Pill> },
              { key: "magnitude", title: "Score", num: true, render: (r) => num(r.magnitude, 4) },
              { key: "period_days", title: "Period (days)", num: true, render: (r) => num(r.period_days, 0) },
              { key: "tag", title: "Tag", render: (r) => r.tag ?? "" },
            ]}
          />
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
        title="Log"
        note={q.data && (q.data.lines.length < q.data.total ? `Last ${q.data.lines.length} of ${q.data.total} lines` : `${q.data.total} lines`)}
      >
        {q.data && q.data.lines.length < q.data.total && <Chip onClick={() => setAll(true)}>Show all</Chip>}
      </PanelHead>
      {q.error ? (
        <ErrorBox error={q.error} retry={q.reload} />
      ) : !q.data ? (
        <Loading what="log" />
      ) : (
        <CodeLines lines={q.data.lines} first={q.data.total - q.data.lines.length + 1} error={(l) => l.includes("[ERROR]")} />
      )}
    </Panel>
  );
}
