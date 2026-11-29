/** One backtest, under its strategy (/strategy/<name>/backtests/<runId>; the old /backtests/<runId> shows the same page).
 * While queued or running (a cloud run, quantlab/runner/): the steps and a progress bar (the algorithm's date), refreshed every 5 seconds.
 * When finished, QuantConnect style: headline statistics, then tabs Overview (equity, drawdown, statistics, conclusion, daily insights),
 * Orders (the fills, trades.csv) and Log. A failed run shows its error first. */
import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Backtest, Charts, Evaluation, InsightDay, InsightRow, Log, Orders } from "../api/types";
import { Lines } from "../charts";
import { CodeLines, DataTable, ErrorBox, fieldStyle, Load, RunStatus } from "../components/console";
import { Conclusion, EvaluationCharts } from "../components/Conclusion";
import { Breadcrumbs, PageHead, PageSection } from "../design/public-chrome";
import { Bar, Chip, Facts, KpiCell, KpiStrip, Loading, Panel, PanelHead, Pill, Segmented } from "../design/ui";
import { day, duration, int, money, num, params, time } from "../lib/format";

const DONE = ["completed", "failed"];
type Tab = "overview" | "orders" | "log";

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
        const name = b.run?.name ?? b.experiment?.name ?? "";
        const x = b.experiment;
        const r = b.run;
        const st = x?.status ?? r?.status ?? "queued";
        const started = x?.started_at ?? r?.started_at;
        const finished = x?.finished_at ?? r?.finished_at;
        const p = (x?.params ?? {}) as { start?: string | null; end?: string | null; params?: Record<string, unknown> };
        const period = r ? `${r.start} → ${r.end}` : `${p.start ? day(p.start) : "from the code"} → ${p.end ? day(p.end) : "last day"}`;
        const who = x?.requested_by ?? (x?.place === "cloud" || r?.where === "cloud" ? "—" : "laptop");
        return (
          <>
            <PageHead
              crumbs={
                <Breadcrumbs
                  items={[
                    { label: "Strategies" },
                    { href: `/strategy/${encodeURIComponent(name)}`, label: <span className="num">{name}</span> },
                    { href: `/strategy/${encodeURIComponent(name)}/backtests`, label: "Backtests" },
                    { label: <span className="num">{b.run_id}</span> },
                  ]}
                />
              }
              title={
                <span className="cx-inline">
                  {name}
                  <RunStatus status={st} />
                  <span className="num ui-meta">{duration(started, finished ?? (done ? null : now))}</span>
                </span>
              }
              lede={
                <span className="num">
                  {period} · {params(r?.params ?? p.params ?? {})} · {r?.code_version ?? x?.code_version ?? "—"} · by {who}
                  {(x?.place ?? r?.where) === "cloud" ? ", in the cloud" : ""}
                </span>
              }
            />
            <PageSection pad="bottom">
              <div className="cx-stack">
                {!done && <Progress b={b} />}
                {st === "failed" && <Failure error={r?.error ?? x?.error ?? "Failed with no message"} runId={b.run_id} hasLog={b.has_log} />}
                {st === "completed" && <Headline stats={r?.statistics ?? {}} />}
                {done && st === "completed" && <Finished b={b} name={name} />}
                <RunFacts b={b} who={who} />
              </div>
            </PageSection>
          </>
        );
      }}
    </Load>
  );
}

/** Queued or running: the steps, and how far the algorithm's clock has got. */
function Progress({ b }: { b: Backtest }) {
  const x = b.experiment;
  const st = x?.status ?? "queued";
  const pr = x?.progress;
  const share = pr && pr.total > 0 ? pr.done / pr.total : 0;
  return (
    <Panel flush>
      <PanelHead title="Progress" note="Refreshes every 5 seconds" />
      <Facts
        rows={[
          { label: "1. Requested", value: <span className="cx-inline"><Pill tone="up">Done</Pill><span className="num">{time(x?.started_at)}</span></span>, num: false },
          {
            label: "2. Runner",
            value: st === "queued" ? <Pill tone="muted">Waiting for a free runner (2 at a time)</Pill> : <Pill tone="up">Started</Pill>,
            num: false,
          },
          {
            label: "3. Algorithm",
            value:
              st === "running" ? (
                <span className="cx-inline">
                  <Bar value={share} width={320} />
                  <span className="num">{pr ? `algorithm date ${pr.day} · ${Math.round(share * 100)}% (${int(pr.done)} of ${int(pr.total)} days)` : "loading data and code…"}</span>
                </span>
              ) : (
                "—"
              ),
            num: false,
          },
          { label: "4. Results", value: "Statistics, charts and orders appear here when it finishes", num: false },
        ]}
      />
    </Panel>
  );
}

function Failure({ error, runId, hasLog }: { error: string; runId: string; hasLog: boolean }) {
  return (
    <div className="cx-stack">
      <Panel flush>
        <PanelHead title="The backtest failed" />
        <div className="cx-foot">
          <Pill tone="down">Error</Pill>
          <span className="c-down num">{error}</span>
        </div>
      </Panel>
      {hasLog && <LogPanel runId={runId} live={false} />}
    </div>
  );
}

/** The headline statistics (the engine's statistics.py, as in run.json). */
function Headline({ stats }: { stats: Record<string, string> }) {
  const s = (k: string) => stats[k] ?? "—";
  if (!stats["End Equity"]) return null;                    // an insights-only algorithm places no orders: no trading statistics
  return (
    <KpiStrip columns={7}>
      <KpiCell size="sm" label="End equity" value={s("End Equity")} />
      <KpiCell size="sm" label="Total return" value={s("Total Return")} sub={stats["Benchmark Return"] ? `SPY ${stats["Benchmark Return"]}` : undefined} />
      <KpiCell size="sm" label="Annual return" value={s("Annual Return")} sub={stats["Benchmark Annual Return"] ? `SPY ${stats["Benchmark Annual Return"]}` : undefined} />
      <KpiCell size="sm" label="Sharpe" value={s("Sharpe Ratio")} sub={`volatility ${s("Annual Volatility")}`} />
      <KpiCell size="sm" label="Max drawdown" value={s("Max Drawdown")} tone="down" />
      <KpiCell size="sm" label="Fills" value={s("Fills")} sub={`turnover ${s("Turnover (Annual)")}/yr`} />
      <KpiCell size="sm" label="Fees" value={s("Fees")} sub={`dividends ${s("Dividends")}`} />
    </KpiStrip>
  );
}

function Finished({ b, name }: { b: Backtest; name: string }) {
  const [tab, setTab] = useState<Tab>("overview");
  const orders = useApi<Orders>(`/backtests/${b.run_id}/orders?limit=1`);
  return (
    <div className="cx-stack">
      <Segmented
        options={[
          { key: "overview", label: "Overview" },
          { key: "orders", label: `Orders${orders.data ? ` (${int(orders.data.total)})` : ""}` },
          { key: "log", label: "Log" },
        ]}
        value={tab}
        onChange={setTab}
      />
      {tab === "overview" && (
        <>
          <AlgoCharts runId={b.run_id} />
          <StatsTable stats={b.run?.statistics ?? {}} />
          {b.summary && <Conclusion s={b.summary} trials={b.trials} />}
          {b.has_evaluation && <Evals runId={b.run_id} />}
          {b.insight_days.length > 0 && <InsightDayPanel runId={b.run_id} days={b.insight_days} />}
          <span className="ui-meta">
            The code: <Link to={`/strategy/${encodeURIComponent(name)}/code`} className="c-accent-ink">strategies/{name}/</Link> (this run used{" "}
            <span className="num">{b.run?.code_version ?? b.experiment?.code_version}</span>)
          </span>
        </>
      )}
      {tab === "orders" && <OrdersPanel runId={b.run_id} />}
      {tab === "log" && (b.has_log ? <LogPanel runId={b.run_id} live={false} /> : <Panel flush><PanelHead title="Log" note="No log" /></Panel>)}
    </div>
  );
}

function StatsTable({ stats }: { stats: Record<string, string> }) {
  const rows = Object.entries(stats);
  if (!rows.length) return null;
  return (
    <Panel flush>
      <PanelHead title="Statistics" note="Computed by the engine (quantlab/engine/statistics.py)" />
      <Facts rows={rows.map(([k, v]) => ({ label: k, value: v }))} />
    </Panel>
  );
}

/** Who, where, versions, timing. */
function RunFacts({ b, who }: { b: Backtest; who: string }) {
  const r = b.run;
  const x = b.experiment;
  return (
    <Panel flush>
      <PanelHead title="Run" />
      <Facts
        rows={[
          { label: "Run ID", value: b.run_id },
          { label: "Requested by", value: who, num: false },
          { label: "Ran on", value: (x?.place ?? r?.where) === "cloud" ? "Cloud runner (read-only)" : "A laptop (ql backtest)", num: false },
          { label: "Code version", value: r?.code_version ?? x?.code_version ?? "—" },
          { label: "Data version", value: r?.data_version ?? x?.data_version ?? "—" },
          { label: "Started", value: time(x?.started_at ?? r?.started_at) },
          { label: "Finished", value: time(x?.finished_at ?? r?.finished_at) },
        ]}
      />
    </Panel>
  );
}

function OrdersPanel({ runId }: { runId: string }) {
  const PAGE = 100;
  const [offset, setOffset] = useState(0);
  const q = useApi<Orders>(`/backtests/${runId}/orders?limit=${PAGE}&offset=${offset}`);
  return (
    <Load q={q} what="orders">
      {(o) => (
        <DataTable
          rows={o.orders}
          rowKey={(_x, i) => `${offset + i}`}
          scroll
          head={<PanelHead title="Orders" note={`Fills at the open after the order; ${int(o.total)} in all, newest first`} />}
          empty="This backtest placed no orders (an insights-only algorithm)."
          cols={[
            { key: "day", title: "Day", width: 110, render: (x) => <span className="num">{x.day}</span> },
            { key: "symbol", title: "Symbol", width: 90, render: (x) => <span className="num">{x.symbol}</span> },
            { key: "side", title: "Side", width: 70, sort: false, render: (x) => ((x.quantity ?? 0) >= 0 ? <Pill tone="up">Buy</Pill> : <Pill tone="down">Sell</Pill>) },
            { key: "quantity", title: "Quantity", num: true, width: 100, render: (x) => num(x.quantity, 0) },
            { key: "price", title: "Fill price", num: true, width: 100, render: (x) => num(x.price, 2) },
            { key: "value", title: "Value", num: true, width: 120, sort: false, render: (x) => money((x.quantity ?? 0) * (x.price ?? 0)) },
            { key: "fee", title: "Fee", num: true, width: 80, render: (x) => num(x.fee, 2) },
            { key: "tag", title: "Tag", render: (x) => x.tag },
          ]}
          foot={
            o.total > PAGE && (
              <span className="cx-inline">
                <Chip onClick={() => setOffset(Math.max(0, offset - PAGE))}>← Newer</Chip>
                <span className="num">
                  {int(offset + 1)}–{int(Math.min(offset + PAGE, o.total))} of {int(o.total)}
                </span>
                <Chip onClick={() => offset + PAGE < o.total && setOffset(offset + PAGE)}>Older →</Chip>
              </span>
            )
          }
        />
      )}
    </Load>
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
      {Object.entries(q.data.charts)
        .sort(([a], [b]) => Number(b === "Equity") - Number(a === "Equity"))   // the equity curve first, as on QuantConnect
        .map(([name, series]) => {
        const rows = new Map<string, Record<string, unknown>>();
        for (const [s, points] of Object.entries(series)) for (const [d, v] of points) rows.set(d, { ...(rows.get(d) ?? { x: d }), [s]: v });
        return <Lines key={name} title={name} data={[...rows.values()]} lines={Object.keys(series).map((s) => ({ key: s, name: s }))} size="sm" />;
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
