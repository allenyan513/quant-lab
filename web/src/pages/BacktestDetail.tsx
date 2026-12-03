/** One backtest, under its strategy (/strategy/<name>/backtests/<runId>; the old /backtests/<runId> shows the same page), laid out as on the
 * approved canvas (https://claude.ai/artifact/9v4sqqhavZwnga1LmpMywU, artboards 6a, 6b, 7), made compact on 2026-12-02 (Allen): one head line,
 * and the results fill the window without the page scrolling (components/results.tsx, shared with the Paper trade tab). Three states:
 *    running            left: the steps with a progress bar (the algorithm's date, written by ql backtest run), the log placeholder; right: the run
 *    failed             left: the error, where it stopped in the strategy's code, the log; right: the run, other ways a run fails
 *    completed          headline KPIs, then tabs (?tab=) Overview (equity vs SPY, drawdown, the algorithm's own charts, returns by year |
 *                       statistics, the run), Positions (at the end), Insights (one day's insights; only for a run that emitted some),
 *                       Orders (the fills, trades.csv), Log, Code (the strategy's code on main)
 * An insights-only algorithm (no orders) has no trading statistics: its Overview shows the algorithm's own charts and the evaluation. */
import { useEffect, useState } from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Backtest, Charts, Evaluation, Holdings, InsightDay, InsightRow, Log, Orders } from "../api/types";
import { Lines } from "../charts";
import { CodeLines, DataTable, ErrorBox, fieldStyle, Load } from "../components/console";
import { EvaluationCharts } from "../components/Conclusion";
import { Headline, LogPanel, OrdersPanel, PerformanceCharts, PositionsTable, ResultsTabs, rowsOf, StatsTable, YearlyReturns } from "../components/results";
import { Breadcrumbs, HeadAction } from "../design/public-chrome";
import { Bar, Empty, Loading, Panel, PanelHead, Pill } from "../design/ui";
import { codeLabel, day, duration, int, num, params, time } from "../lib/format";

const DONE = ["completed", "failed"];
const STATUS_WORD: Record<string, string> = { queued: "Queued", running: "Running", completed: "Succeeded", failed: "Failed" };
type Tab = "overview" | "positions" | "insights" | "orders" | "log" | "code";

/** What every state needs about the run, from run.json (written by the engine) or, before it exists, the experiments row. */
function facts(b: Backtest) {
  const x = b.experiment;
  const r = b.run;
  const p = (x?.params ?? {}) as { start?: string | null; end?: string | null; params?: Record<string, unknown> };
  const cloud = (x?.place ?? r?.where) === "cloud";
  return {
    name: r?.name ?? x?.name ?? "",
    status: x?.status ?? r?.status ?? "queued",
    started: x?.started_at ?? r?.started_at ?? null,
    finished: x?.finished_at ?? r?.finished_at ?? null,
    period: r?.start ? `${r.start} → ${r.end}` : `${p.start ? day(p.start) : "from the code"} → ${p.end ? day(p.end) : "last day"}`,
    params: params(r?.params ?? p.params ?? {}),
    code: r?.code_version ?? x?.code_version ?? null,
    data: r?.data_version ?? x?.data_version ?? null,
    cloud,
    who: x?.requested_by ?? (cloud ? "a cloud job" : "a laptop"),
    error: r?.error ?? x?.error ?? null,
  };
}
type Facts = ReturnType<typeof facts>;

export default function BacktestDetail() {
  const { runId } = useParams();
  const [done, setDone] = useState(false);
  const [now, setNow] = useState(() => new Date().toISOString());
  const q = useApi<Backtest>(`/backtests/${runId}`, { refresh: done ? 0 : 5 });
  const status = q.data?.experiment?.status ?? q.data?.run?.status;
  useEffect(() => setDone(!!status && DONE.includes(status)), [status]);
  useEffect(() => {
    if (done) return;
    const t = setInterval(() => setNow(new Date().toISOString()), 1000);
    return () => clearInterval(t);
  }, [done]);
  return (
    <Load q={q} what="backtest">
      {(b) => {
        const f = facts(b);
        const base = `/strategy/${encodeURIComponent(f.name)}`;
        const took = duration(f.started, f.finished ?? (done ? null : now));
        const pill = `${STATUS_WORD[f.status] ?? f.status} · ${f.status === "failed" ? "after " : ""}${took}`;
        return (
          <div className="cx-page-fill">
            <div className="cx-page-head">
              <Breadcrumbs
                items={[
                  { label: "Strategies" },
                  { href: base, label: <span className="num">{f.name}</span> },
                  { href: `${base}/backtests`, label: "Backtests" },
                  { label: <span className="num">{b.run_id}</span> },
                ]}
              />
              <div className="cx-results-head">
                <h1 className="cx-results-title num">{f.name}</h1>
                <Pill tone={f.status === "completed" ? "up" : f.status === "failed" ? "down" : f.status === "running" ? "accent" : "muted"}>{pill}</Pill>
                <span className="ui-meta num">
                  {f.period} · {f.params} · {codeLabel(f.code)} · by {f.who}
                </span>
                <span className="cx-grow" />
                {f.status === "completed" ? <HeadAction href={`${base}/backtests`}>Compare</HeadAction> : <HeadAction href={base}>Back to strategy</HeadAction>}
              </div>
            </div>
            <div className="cx-page-body">
              {f.status === "completed" ? (
                <Finished b={b} f={f} took={took} />
              ) : (
                <div className="cx-results-row">
                  <div className="cx-results-col">{f.status === "failed" ? <Failure b={b} f={f} /> : <Progress b={b} />}</div>
                  <div className="cx-results-col">
                    <RunPanel b={b} f={f} took={took} />
                    <Panel>
                      <h3 className="tu-note-t">{f.status === "failed" ? "Run it again" : "Runs on a laptop"}</h3>
                      <p className="tu-note">
                        {f.status === "failed" ? "Fix the code, then on your laptop: " : "Started with "}
                        <span className="num">uv run ql backtest run {f.name}</span>
                        {f.status === "failed"
                          ? ". Each run is a new backtest here."
                          : ". This page follows it; a run stopped on the laptop (Ctrl-C, a closed lid) stays running here."}
                      </p>
                    </Panel>
                  </div>
                </div>
              )}
            </div>
          </div>
        );
      }}
    </Load>
  );
}

/** The run's facts: the right rail of every state. */
function RunPanel({ b, f, took }: { b: Backtest; f: Facts; took: string }) {
  return (
    <Panel flush>
      <PanelHead title="Run" />
      <dl className="cx-kv" style={{ gridTemplateColumns: "110px minmax(0, 1fr)", gap: "8px 12px", padding: "12px 16px 16px" }}>
        <dt>Run ID</dt>
        <dd className="num">{b.run_id}</dd>
        <dt>Strategy</dt>
        <dd>
          <Link to={`/strategy/${encodeURIComponent(f.name)}`} className="num c-accent-ink">
            {f.name}
          </Link>
        </dd>
        <dt>Period</dt>
        <dd className="num">{f.period}</dd>
        <dt>Parameters</dt>
        <dd className="num">{f.params}</dd>
        <dt>Code</dt>
        <dd className="num">{codeLabel(f.code)}</dd>
        <dt>Data</dt>
        <dd className="num">{f.data ?? "—"}</dd>
        <dt>Run by</dt>
        <dd>{f.who}</dd>
        <dt>Where</dt>
        <dd>
          {f.cloud ? (
            <>
              A cloud job
            </>
          ) : (
            "A laptop (ql backtest run)"
          )}
        </dd>
        <dt>Took</dt>
        <dd className="num">{took}</dd>
      </dl>
    </Panel>
  );
}

/** Queued or running: the four steps, and how far the algorithm's clock has got. */
function Progress({ b }: { b: Backtest }) {
  const x = b.experiment;
  const running = (x?.status ?? "running") === "running";
  const pr = x?.progress;
  const share = pr && pr.total > 0 ? pr.done / pr.total : 0;
  return (
    <>
      <Panel flush>
        <PanelHead title="Progress">
          <span className="ui-meta">refreshes every 5 s</span>
        </PanelHead>
        <ol className="cx-steps">
          <li>
            <span className="cx-step-mark" data-state="done" aria-hidden>
              ✓
            </span>
            <span>
              <b>Started</b>
              <br />
              <span className="ui-meta">ql backtest run registered the run</span>
            </span>
            <span className="num ui-meta">{time(x?.started_at)}</span>
          </li>
          <li>
            <span className="cx-step-mark" data-state={running ? "done" : "now"} aria-hidden>
              {running ? "✓" : "2"}
            </span>
            <span>
              <b>{running ? "Data and code loaded" : "Waiting"}</b>
              <br />
              <span className="ui-meta">The laptop's copy of the data and its strategies/ folder</span>
            </span>
            <span className="num ui-meta">—</span>
          </li>
          <li>
            <span className="cx-step-mark" data-state={running ? "now" : undefined} aria-hidden>
              3
            </span>
            <span className="cx-stack-sm">
              <b>Running the algorithm</b>
              {running && (
                <span className="cx-inline">
                  <Bar value={share} width={320} />
                  <span className="num ui-meta">{pr ? `algorithm date ${pr.day} · ${Math.round(share * 100)}%` : "loading data and code…"}</span>
                </span>
              )}
            </span>
            <span className="num ui-meta">{pr ? `${int(pr.done)} / ${int(pr.total)} days` : "—"}</span>
          </li>
          <li>
            <span className="cx-step-mark" aria-hidden>
              4
            </span>
            <span>
              <b className="c-muted">Statistics, charts and orders</b>
              <br />
              <span className="ui-meta">Uploaded when it finishes; this page turns into the result</span>
            </span>
            <span className="num ui-meta">—</span>
          </li>
        </ol>
      </Panel>
      <Panel flush>
        <PanelHead title="Log" />
        <Empty>The log shows here when the run finishes.</Empty>
      </Panel>
    </>
  );
}

const TRACE = /File "[^"]*strategies\/[^/"]+\/([^"]+\.py)", line (\d+), in (\S+)/;
const LOG_DAY = /^(\d{4}-\d{2}-\d{2})/;

/** Failed: the error, where it stopped in the strategy's own code (from the traceback in the log), and the log. */
function Failure({ b, f }: { b: Backtest; f: Facts }) {
  const log = useApi<Log>(b.has_log ? `/backtests/${b.run_id}/log?tail=500` : null);
  const lines = log.data?.lines ?? [];
  const hit = [...lines].reverse().map((l) => l.match(TRACE)).find(Boolean) ?? null;
  const at = hit ? { file: hit[1], line: Number(hit[2]), fn: hit[3] } : null;
  const errDay = lines.find((l) => l.includes("[ERROR]"))?.match(LOG_DAY)?.[1];
  const code = useApi<string>(at ? `/strategies/${encodeURIComponent(f.name)}/files/${at.file}` : null, { text: true });
  const first = at ? Math.max(1, at.line - 3) : 1;
  const excerpt = at && code.data ? code.data.split("\n").slice(first - 1, at.line + 1) : null;
  return (
    <>
      <Panel className="cx-failure">
        <h2 className="ui-ph-t c-down">The algorithm raised an error</h2>
        <p className="num c-down" style={{ margin: "8px 0" }}>
          {f.error}
        </p>
        <p className="ui-meta" style={{ margin: 0 }}>
          {at ? (
            <>
              At <span className="num">{at.file}</span> line {at.line}, in <span className="num">{at.fn}</span>
              {errDay ? (
                <>
                  , algorithm date <span className="num">{errDay}</span>
                </>
              ) : null}
              .{" "}
            </>
          ) : null}
          The code is the strategy's own; fix it in git and run again.
        </p>
      </Panel>
      {at && excerpt && (
        <Panel flush>
          <PanelHead title="Where it stopped">
            <span className="ui-meta num">{at.file}</span>
          </PanelHead>
          <CodeLines lines={excerpt} first={first} error={(l) => l === excerpt[at.line - first]} />
        </Panel>
      )}
      {b.has_log && <LogPanel base={`/backtests/${b.run_id}`} file={b.run_id} />}
    </>
  );
}

function Finished({ b, f, took }: { b: Backtest; f: Facts; took: string }) {
  const [sp] = useSearchParams();
  const path = useLocation().pathname;
  const tab = (["positions", "insights", "orders", "log", "code"].includes(sp.get("tab") ?? "") ? sp.get("tab") : "overview") as Tab;
  const stats = b.run?.statistics ?? {};
  const traded = !!stats["End Equity"];
  const orders = useApi<Orders>(`/backtests/${b.run_id}/orders?limit=1`);
  const log = useApi<Log>(b.has_log ? `/backtests/${b.run_id}/log?tail=1` : null);
  const charts = useApi<Charts>(traded ? `/backtests/${b.run_id}/charts` : null);
  const held = useApi<Holdings>(`/backtests/${b.run_id}/positions`);
  return (
    <div className="cx-results">
      {traded && <Headline stats={stats} />}
      <ResultsTabs
        items={[
          { key: "overview", href: path, label: "Overview", on: tab === "overview" },
          { key: "positions", href: `${path}?tab=positions`, label: "Positions", count: held.data?.positions.length ?? null, on: tab === "positions" },
          ...(b.insight_days.length > 0 ? [{ key: "insights", href: `${path}?tab=insights`, label: "Insights", count: b.insight_days.length, on: tab === "insights" }] : []),
          { key: "orders", href: `${path}?tab=orders`, label: "Orders", count: orders.data?.total ?? null, on: tab === "orders" },
          { key: "log", href: `${path}?tab=log`, label: "Log", count: log.data?.total ?? null, on: tab === "log" },
          { key: "code", href: `${path}?tab=code`, label: "Code", on: tab === "code" },
        ]}
      />
      {tab === "overview" && (
        <div className="cx-results-row">
          <div className="cx-results-col">
            {traded ? charts.data ? <PerformanceCharts charts={charts.data.charts} /> : <Loading what="charts" /> : <AlgoCharts runId={b.run_id} skip={[]} />}
            {traded && <AlgoCharts runId={b.run_id} skip={["Equity", "Drawdown"]} />}
            {b.has_evaluation && <Evals runId={b.run_id} />}
          </div>
          <div className="cx-results-col">
            <StatsTable stats={stats} />
            {charts.data && <YearlyReturns charts={charts.data.charts} />}
            <RunPanel b={b} f={f} took={took} />
          </div>
        </div>
      )}
      {tab === "positions" && (
        <div className="cx-fill-grow">
          <Load q={held}>
            {(h) => (
              <PositionsTable
                h={h}
                file={b.run_id}
                empty={h.day ? "No positions: the backtest ended in cash." : traded ? "This run kept no positions (backtests from before 2026-12-02): run it again to see them." : "This backtest placed no orders (an insights-only algorithm)."}
              />
            )}
          </Load>
        </div>
      )}
      {tab === "insights" && (
        <div className="cx-fill-grow">
          {b.insight_days.length > 0 ? (
            <InsightDayPanel runId={b.run_id} days={b.insight_days} />
          ) : (
            <Panel flush>
              <Empty>This backtest emitted no insights.</Empty>
            </Panel>
          )}
        </div>
      )}
      {tab === "orders" && (
        <div className="cx-fill-grow">
          <OrdersPanel base={`/backtests/${b.run_id}`} file={b.run_id} empty="This backtest placed no orders (an insights-only algorithm)." />
        </div>
      )}
      {tab === "log" && (
        <div className="cx-fill-grow">
          {b.has_log ? (
            <LogPanel base={`/backtests/${b.run_id}`} file={b.run_id} download />
          ) : (
            <Panel flush>
              <Empty>This run wrote no log.</Empty>
            </Panel>
          )}
        </div>
      )}
      {tab === "code" && (
        <div className="cx-fill-grow">
          <CodeTab name={f.name} used={f.code} />
        </div>
      )}
    </div>
  );
}

/** The strategy's code on main. The site keeps no copy per run, so this says which version the run used. */
function CodeTab({ name, used }: { name: string; used: string | null }) {
  const q = useApi<string>(`/strategies/${encodeURIComponent(name)}/files/main.py`, { text: true });
  return (
    <Panel flush>
      <PanelHead
        title="Code"
        note={
          <>
            This run used <span className="num">{codeLabel(used)}</span>; shown is main.py on main now, which may have changed since
          </>
        }
      >
        <Link to={`/strategy/${encodeURIComponent(name)}/code`} className="c-accent-ink">
          All files →
        </Link>
      </PanelHead>
      {q.error ? <ErrorBox error={q.error} retry={q.reload} /> : q.data === undefined ? <Loading what="code" /> : <CodeLines lines={q.data.split("\n")} />}
    </Panel>
  );
}

function Evals({ runId }: { runId: string }) {
  const q = useApi<Evaluation>(`/backtests/${runId}/evaluation`);
  return <Load q={q} what="evaluation">{(ev) => <EvaluationCharts ev={ev} />}</Load>;
}

/** Charts the algorithm plotted itself (an insights-only one: its insight count); `skip` leaves out the ones drawn elsewhere. */
function AlgoCharts({ runId, skip }: { runId: string; skip: string[] }) {
  const q = useApi<Charts>(`/backtests/${runId}/charts`);
  const charts = Object.entries(q.data?.charts ?? {}).filter(([name]) => !skip.includes(name));
  if (!charts.length) return null;
  return (
    <>
      {charts.map(([name, series]) => (
        <Lines key={name} title={name} data={rowsOf(series)} lines={Object.keys(series).map((s) => ({ key: s, name: s }))} size="sm" />
      ))}
    </>
  );
}

const DIRECTION: Record<InsightRow["direction"], { label: string; tone: "up" | "down" | "muted" }> = {
  up: { label: "Up", tone: "up" },
  down: { label: "Down", tone: "down" },
  flat: { label: "Flat", tone: "muted" },
};

/** The insights issued on one day (the engine's insights/<date>.json), highest score first, in one panel that fills the tab. An insight
 * dated D is issued before D's open, so it could see closes up to the trading day before ("saw closes through"). Picking another day keeps
 * the current table until the new one arrives. */
function InsightDayPanel({ runId, days }: { runId: string; days: string[] }) {
  const [d, setD] = useState(days[days.length - 1]);
  const q = useApi<InsightDay>(`/backtests/${runId}/insights/${d}`);
  const [shown, setShown] = useState<InsightDay>();
  useEffect(() => {
    if (q.data) setShown(q.data);
  }, [q.data]);
  if (!shown) return <Load q={q} what="insights">{() => null}</Load>;
  return (
    <DataTable
      rows={shown.insights}
      rowKey={(r, i) => `${r.sid ?? r.symbol}-${i}`}
      sort={{ key: "magnitude", desc: true }}
      scroll
      empty="No insights on this day."
      head={
        <PanelHead
          title="Insights"
          note={
            <>
              <span className="num">{int(shown.insights.length)}</span> issued before the <span className="num">{d}</span> open · saw closes through{" "}
              <span className="num">{shown.data_through ?? "—"}</span> · insights on <span className="num">{days.length}</span> days
            </>
          }
        >
          <select value={d} onChange={(e) => setD(e.target.value)} style={fieldStyle} aria-label="Insight day">
            {[...days].reverse().map((x) => (
              <option key={x}>{x}</option>
            ))}
          </select>
        </PanelHead>
      }
      cols={[
        { key: "symbol", title: "Symbol", render: (r) => <span className="num">{r.symbol}</span> },
        { key: "direction", title: "Insight", render: (r) => <Pill tone={DIRECTION[r.direction].tone}>{DIRECTION[r.direction].label}</Pill> },
        { key: "magnitude", title: "Score", num: true, render: (r) => num(r.magnitude, 4) },
        { key: "period_days", title: "Period (days)", num: true, render: (r) => num(r.period_days, 0) },
        { key: "tag", title: "Tag", render: (r) => r.tag ?? "" },
      ]}
    />
  );
}

