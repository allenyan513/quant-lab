/** One strategy, the unit of work (2026-11-28: a strategy = a project = an algorithm, strategies/<name>/). Tabs:
 *    Overview       latest finished backtest, equity of recent backtests, recent backtests, facts
 *    Code           the files of strategies/<name>/ in this server's code (main), read only
 *    Backtests      every backtest, laptop (`ql backtest`) or cloud (Run backtest); tick several to overlay their equity
 *    Daily results  a live strategy only: its daily result files (results/<name>/<date>.json, quantlab/outputs.py), ?day= picks a day
 * "Run backtest" (the run permission, every member) queues a cloud backtest of the code on main (components/RunBacktest.tsx);
 * one backtest opens at /strategy/<name>/backtests/<runId> (BacktestDetail). */
import { useEffect, useMemo, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { InsightRow, ResultFile, ResultIndex, StrategyCode, TeamBacktest, TeamCurves, TeamStrategyDetail } from "../api/types";
import { Lines } from "../charts";
import { CodeLines, DataTable, ErrorBox, fieldStyle, Load, RunStatus } from "../components/console";
import { useCan } from "../components/me";
import { RunBacktestButton } from "../components/RunBacktest";
import { Breadcrumbs, EntityHead, PageSection, TabStrip } from "../design/public-chrome";
import { Chip, Empty, Facts, KpiCell, KpiStrip, Loading, Panel, PanelHead, PanelLink, Pill } from "../design/ui";
import { day, int, num, params, time } from "../lib/format";

/** Statistics listed in the table (computed by statistics.py; names match the ones in run.json). */
export const KPIS = ["Annual Return", "Excess Annual Return", "Sharpe Ratio", "Max Drawdown", "Annual Volatility", "Turnover (Annual)"] as const;
type Tab = "overview" | "code" | "backtests" | "results";

const stat = (b: TeamBacktest, k: string) => b.summary?.statistics?.[k] ?? "—";
export const runPath = (name: string, runId: string) => `/strategy/${encodeURIComponent(name)}/backtests/${runId}`;
const runParams = (b: TeamBacktest) => params(((b.params as { params?: Record<string, unknown> }).params) ?? {});

export function runSpan(b: TeamBacktest): string {
  const p = b.params as { start?: string | null; end?: string | null };
  return `${p.start ? day(p.start) : "set in the algorithm"} → ${p.end ? day(p.end) : "last day"}`;
}

/** How a backtest is named in the legend and table: time plus parameters. */
const label = (b: TeamBacktest) => `${time(b.started_at)} ${runParams(b)}`;

/** Who started it and where: a cloud run shows the member, a laptop run "laptop". */
export function Who({ by, place }: { by: string | null; place: string }) {
  if (place !== "cloud") return <Pill tone="muted">Laptop</Pill>;
  return (
    <span className="ui-nw">
      <Pill tone="accent">Cloud</Pill> {by ?? "—"}
    </span>
  );
}

/** Engine and code flags: backtests with a modified engine are not compared with others'; with uncommitted changes, the code version gets -dirty. */
function Flags({ b }: { b: TeamBacktest }) {
  return (
    <span className="cx-inline">
      <span className="num">{b.code_version.replace(/-dirty$/, "")}</span>
      {b.code_version.endsWith("-dirty") && <Pill tone="muted">Uncommitted changes</Pill>}
      {b.engine_standard === false && <Pill tone="warn">Engine modified</Pill>}
    </span>
  );
}

/** Equity curves of the ticked backtests on one chart; the benchmark (SPY) comes from the first one. */
function Curves({ name, runs }: { name: string; runs: TeamBacktest[] }) {
  const ids = runs.map((r) => r.run_id).join(",");
  const q = useApi<TeamCurves>(ids ? `/team/strategies/${encodeURIComponent(name)}/curves?ids=${ids}` : null);
  const data = useMemo(() => {
    const rows = new Map<string, Record<string, unknown>>();
    for (const [i, c] of (q.data?.curves ?? []).entries()) {
      c.dates.forEach((d, k) => {
        const row = rows.get(d) ?? { x: d };
        row[c.run_id] = c.strategy[k];
        if (i === 0) row.benchmark = c.benchmark[k];
        rows.set(d, row);
      });
    }
    return [...rows.values()].sort((a, b) => String(a.x).localeCompare(String(b.x)));
  }, [q.data]);
  if (!runs.length) {
    return (
      <Panel flush>
        <Empty>Select a backtest with a curve in the table to plot its equity here.</Empty>
      </Panel>
    );
  }
  return (
    <Lines
      title="Equity"
      note="Starts at 1; the dashed line is the benchmark (SPY, total return)"
      size="lg"
      data={data}
      yFormat={(v) => `${((v - 1) * 100).toFixed(0)}%`}
      lines={[...runs.map((r) => ({ key: r.run_id, name: label(r) })), { key: "benchmark", name: "Benchmark", dashed: true }]}
    />
  );
}

/** The backtests table; `pick` adds the Plot column. */
function BacktestTable({ name, rows, pick, empty }: { name: string; rows: TeamBacktest[]; pick?: { picked: string[]; toggle: (id: string) => void }; empty: string }) {
  return (
    <DataTable
      rows={rows}
      rowKey={(b) => b.run_id}
      scroll
      empty={empty}
      cols={[
        ...(pick
          ? [
              {
                key: "pick",
                title: "Plot",
                width: 64,
                sort: false as const,
                render: (b: TeamBacktest) =>
                  b.has_curve ? (
                    <Chip pressed={pick.picked.includes(b.run_id)} onClick={() => pick.toggle(b.run_id)}>
                      {pick.picked.includes(b.run_id) ? "Selected" : "Select"}
                    </Chip>
                  ) : (
                    <span className="ui-meta">—</span>
                  ),
              },
            ]
          : []),
        {
          key: "started_at",
          title: "Started",
          width: 150,
          render: (b) => (
            <Link to={runPath(name, b.run_id)} className="num c-accent-ink">
              {time(b.started_at)}
            </Link>
          ),
        },
        { key: "status", title: "Status", width: 84, render: (b) => <RunStatus status={b.status} /> },
        { key: "span", title: "Period", width: 200, render: (b) => <span className="num">{runSpan(b)}</span>, sort: false },
        { key: "params", title: "Params", width: 120, sort: false, render: (b) => <span className="num">{runParams(b)}</span> },
        { key: "by", title: "By", width: 200, sort: false, render: (b) => <Who by={b.requested_by} place={b.place} /> },
        ...KPIS.map((k) => ({ key: k, title: k, num: true, width: 92, sort: false as const, render: (b: TeamBacktest) => <span className="num">{stat(b, k)}</span> })),
        { key: "code_version", title: "Code", width: 200, render: (b) => <Flags b={b} />, sort: false },
        { key: "error", title: "Error", wrap: true, sort: false, render: (b) => (b.error ? <span className="c-down">{b.error}</span> : "") },
      ]}
    />
  );
}

function Overview({ d }: { d: TeamStrategyDetail }) {
  const name = d.strategy.name;
  const latest = d.backtests.find((b) => b.status === "completed" && b.summary?.statistics);
  const recent = d.backtests.filter((b) => b.has_curve).slice(0, 2);
  const s = latest?.summary?.statistics ?? {};
  return (
    <div className="cx-stack">
      {latest ? (
        <Panel flush>
          <PanelHead
            title="Latest backtest"
            note={
              <span className="num">
                {runSpan(latest)} · {runParams(latest)} · {time(latest.started_at)}
              </span>
            }
          >
            <Link to={runPath(name, latest.run_id)} className="c-accent-ink">
              Open result →
            </Link>
          </PanelHead>
          <KpiStrip columns={5}>
            <KpiCell label="Total return" value={s["Total Return"] ?? "—"} sub={s["Benchmark Return"] ? `SPY ${s["Benchmark Return"]}` : undefined} />
            <KpiCell label="Annual return" value={s["Annual Return"] ?? "—"} sub={s["Benchmark Annual Return"] ? `SPY ${s["Benchmark Annual Return"]}` : undefined} />
            <KpiCell label="Sharpe" value={s["Sharpe Ratio"] ?? "—"} />
            <KpiCell label="Max drawdown" value={s["Max Drawdown"] ?? "—"} tone="down" />
            <KpiCell label="Fills" value={s["Fills"] ?? "—"} />
          </KpiStrip>
        </Panel>
      ) : (
        <Panel flush>
          <Empty>No finished backtest yet. Press Run backtest above, or run one on your machine: uv run ql backtest {name}</Empty>
        </Panel>
      )}
      <Curves name={name} runs={recent} />
      <Panel flush>
        <PanelHead title="Recent backtests" />
        <BacktestTable name={name} rows={d.backtests.slice(0, 5)} empty="No backtests yet." />
        {d.backtests.length > 5 && <PanelLink href={`/strategy/${encodeURIComponent(name)}/backtests`}>All {d.backtests.length} backtests</PanelLink>}
      </Panel>
      <Facts
        rows={[
          { label: "Name", value: name },
          { label: "Live", value: d.strategy.live ? <Pill tone="accent">Live: writes a result every day</Pill> : <Pill tone="muted">Backtest only</Pill>, num: false },
          { label: "Version", value: d.strategy.version ?? "—" },
          { label: "Author", value: d.strategy.owner ?? "— (not registered with ql new)", num: false },
          { label: "Registered", value: d.strategy.created_at ? day(d.strategy.created_at) : "—" },
          { label: "Parameters", value: d.code ? params(d.code.parameters) : "—" },
          { label: "Code", value: `strategies/${name}/ at ${d.code?.version ?? "— (not on main yet)"}` },
        ]}
      />
    </div>
  );
}

function Code({ name, code }: { name: string; code: StrategyCode | null }) {
  const [file, setFile] = useState("main.py");
  const q = useApi<string>(code ? `/strategies/${encodeURIComponent(name)}/files/${file}` : null, { text: true });
  if (!code)
    return (
      <Panel flush>
        <Empty>strategies/{name}/ is not in this server's code yet: it shows here, and can run in the cloud, once it is merged into main.</Empty>
      </Panel>
    );
  return (
    <div className="cx-side">
      <Panel flush>
        <PanelHead title="Files" note={`${code.files.length} files`} />
        <div className="cx-files">
          {code.files.map((f) => (
            <button key={f} type="button" aria-pressed={f === file} onClick={() => setFile(f)}>
              {f}
            </button>
          ))}
        </div>
      </Panel>
      <Panel flush>
        <PanelHead title={<span className="num">{file}</span>} note={<>Read only · <span className="num">{code.version}</span> · change it in git</>} />
        {q.error ? <ErrorBox error={q.error} retry={q.reload} /> : q.data === undefined ? <Loading what="code" /> : <CodeLines lines={q.data.split("\n")} />}
      </Panel>
    </div>
  );
}

function Backtests({ d }: { d: TeamStrategyDetail }) {
  const [picked, setPicked] = useState<string[] | null>(null);
  const withCurve = d.backtests.filter((b) => b.has_curve);
  useEffect(() => {
    if (picked === null) setPicked(withCurve.slice(0, 1).map((b) => b.run_id));   // by default tick the latest backtest that has a curve
  }, [d]); // eslint-disable-line react-hooks/exhaustive-deps
  const toggle = (id: string) => setPicked((p) => ((p ?? []).includes(id) ? (p ?? []).filter((x) => x !== id) : [...(p ?? []), id]));
  const chosen = withCurve.filter((b) => (picked ?? []).includes(b.run_id));
  return (
    <div className="cx-stack">
      <Curves name={d.strategy.name} runs={chosen} />
      <BacktestTable
        name={d.strategy.name}
        rows={d.backtests}
        pick={{ picked: picked ?? [], toggle }}
        empty={`No backtests yet. Press Run backtest, or run one locally: uv run ql backtest ${d.strategy.name} --start 2015-01-01`}
      />
    </div>
  );
}

const DIRECTION: Record<InsightRow["direction"], { label: string; tone: "up" | "down" | "muted" }> = {
  up: { label: "Up", tone: "up" },
  down: { label: "Down", tone: "down" },
  flat: { label: "Flat", tone: "muted" },
};

/** The latest daily result of a live strategy, or the day in ?day= (the overview board links here). The picker lists every day in results/<name>/index.json. */
function LatestResult({ name }: { name: string }) {
  const [sp, setSp] = useSearchParams();
  const index = useApi<ResultIndex>(`/team/strategies/${encodeURIComponent(name)}/results`);
  const days = index.data?.days ?? [];
  const picked = sp.get("day") ?? index.data?.latest ?? days[days.length - 1] ?? null;
  const q = useApi<ResultFile>(picked ? `/team/strategies/${encodeURIComponent(name)}/results/${picked}` : null);
  const pick = (d: string) => {
    const next = new URLSearchParams(sp);
    if (d === index.data?.latest) next.delete("day");
    else next.set("day", d);
    setSp(next, { replace: true });
  };
  if (index.error?.status === 404)
    return (
      <Panel flush>
        <PanelHead title="Latest result" />
        <Empty>No result written yet. The daily pipeline writes results/{name}/&lt;date&gt;.json after the US close.</Empty>
      </Panel>
    );
  return (
    <Load q={index} what="results">
      {(ix) => (
        <div className="cx-stack">
          <Panel flush>
            <PanelHead title={picked === ix.latest ? "Latest result" : "Result"} note={`${int(ix.days.length)} days written`}>
              <select value={picked ?? ""} onChange={(e) => pick(e.target.value)} style={fieldStyle} aria-label="Result day">
                {[...ix.days].reverse().map((x) => (
                  <option key={x}>{x}</option>
                ))}
              </select>
            </PanelHead>
          </Panel>
          {q.error?.status === 404 ? (
            <Panel flush>
              <Empty>No result for {picked}.</Empty>
            </Panel>
          ) : (
            <Load q={q} what="result">
              {(r) => <ResultBody r={r} />}
            </Load>
          )}
        </div>
      )}
    </Load>
  );
}

function ResultBody({ r }: { r: ResultFile }) {
  const n = (d: InsightRow["direction"]) => r.insights.filter((i) => i.direction === d).length;
  return (
    <>
      <KpiStrip columns={4}>
        <KpiCell label="As of" value={r.as_of} sub={`Data through ${r.data_through ?? "—"}`} />
        <KpiCell label="Version" value={r.version ?? "—"} sub={r.horizon || undefined} />
        <KpiCell label="Insights" value={int(r.insights.length)} sub={`${int(n("up"))} up · ${int(n("down"))} down · ${int(n("flat"))} flat`} />
        <KpiCell label="Generated" value={time(r.generated_at)} sub={<span className="num">{r.code_version ?? "—"}</span>} />
      </KpiStrip>
      <DataTable
        rows={r.insights}
        rowKey={(x, i) => `${x.sid ?? x.symbol}-${i}`}
        sort={{ key: "magnitude", desc: true }}
        scroll
        empty="No insights in this file."
        cols={[
          { key: "symbol", title: "Symbol", width: 100, render: (x) => <span className="num">{x.symbol}</span> },
          { key: "direction", title: "Direction", width: 90, render: (x) => <Pill tone={DIRECTION[x.direction].tone}>{DIRECTION[x.direction].label}</Pill> },
          { key: "magnitude", title: "Magnitude", num: true, width: 100, render: (x) => num(x.magnitude, 4) },
          { key: "tag", title: "Tag", wrap: true, render: (x) => x.tag ?? "" },
        ]}
      />
    </>
  );
}

export default function TeamStrategy() {
  const { name = "", tab: raw } = useParams();
  const canRun = useCan("run");
  const [sp] = useSearchParams();
  const q = useApi<TeamStrategyDetail>(`/team/strategies/${encodeURIComponent(name)}`, { refresh: 15 });
  return (
    <Load q={q} what="strategy">
      {(d) => {
        const live = !!d.strategy.live;
        const tab: Tab = raw === "code" || raw === "backtests" || (raw === "results" && live) ? raw : live && sp.get("day") ? "results" : "overview";
        const base = `/strategy/${encodeURIComponent(name)}`;
        const items = [
          { key: "overview", href: base, label: "Overview", on: tab === "overview" },
          { key: "code", href: `${base}/code`, label: "Code", on: tab === "code" },
          { key: "backtests", href: `${base}/backtests`, label: "Backtests", count: d.backtests.length, on: tab === "backtests" },
          ...(live ? [{ key: "results", href: `${base}/results`, label: "Daily results", on: tab === "results" }] : []),
        ];
        return (
          <>
            <EntityHead
              crumbs={<Breadcrumbs items={[{ label: "Strategies" }, { label: <span className="num">{d.strategy.name}</span> }]} />}
              title={
                <h1 className="page-title cx-inline">
                  {d.strategy.title || d.strategy.name}
                  {live ? <Pill tone="accent">Live</Pill> : <Pill tone="muted">Backtest only</Pill>}
                </h1>
              }
              meta={
                <>
                  <span>{d.strategy.description || "(No description yet)"}</span>
                  <span className="ui-meta">
                    {d.strategy.owner ? `By ${d.strategy.owner} · ` : ""}
                    <span className="num">strategies/{d.strategy.name}/</span>
                    {d.code && (
                      <>
                        {" "}
                        at <span className="num">{d.code.version}</span>
                      </>
                    )}
                  </span>
                </>
              }
              figures={canRun && d.code ? <RunBacktestButton name={d.strategy.name} code={d.code} /> : undefined}
              tabs={<TabStrip items={items} />}
            />
            <PageSection pad="bottom">
              {tab === "overview" && <Overview d={d} />}
              {tab === "code" && <Code name={d.strategy.name} code={d.code} />}
              {tab === "backtests" && <Backtests d={d} />}
              {tab === "results" && <LatestResult name={d.strategy.name} />}
            </PageSection>
          </>
        );
      }}
    </Load>
  );
}
