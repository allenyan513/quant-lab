/** One strategy, the unit of work (2026-11-28: a strategy = a project = an algorithm, strategies/<name>/), laid out as on the approved canvas
 * (https://claude.ai/artifact/9v4sqqhavZwnga1LmpMywU, artboards 1–5). Tabs:
 *    Overview       left: latest backtest (KPIs), equity of recent backtests, recent backtests; right: About, how to change or add a strategy
 *    Code           left: the file's code (read only, this server's code = main); right: the files, where to change them
 *    Backtests      filters (status, who, where), the table; tick two or more and "Compare" plots them on the Overview (?ids=)
 *    Daily results  a live strategy only: its daily result files (results/<name>/<date>.json), ?day= picks a day
 * "Run backtest" (the run permission, every member) queues a cloud backtest of main (components/RunBacktest.tsx);
 * one backtest opens at /strategy/<name>/backtests/<runId> (BacktestDetail).
 * An insights-only strategy (no orders) has no trading statistics or equity: its blocks say so instead of showing dashes. */
import { useMemo, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { InsightRow, ResultFile, ResultIndex, StrategyCode, TeamBacktest, TeamCurves, TeamStrategyDetail } from "../api/types";
import { Lines } from "../charts";
import { Button, CodeLines, DataTable, ErrorBox, fieldStyle, Load, RunStatus } from "../components/console";
import { useCan, useMe } from "../components/me";
import { RunBacktestButton } from "../components/RunBacktest";
import { Breadcrumbs, EntityHead, PageSection, TabStrip } from "../design/public-chrome";
import { Chip, Empty, KpiCell, KpiStrip, Loading, Panel, PanelHead, Pill } from "../design/ui";
import { codeLabel, day, dollars, duration, int, num, params, time } from "../lib/format";

type Tab = "overview" | "code" | "backtests" | "results";
const GITHUB = "https://github.com/allenyan513/quant-lab/blob/main";

const stats = (b: TeamBacktest) => b.summary?.statistics ?? {};
/** A backtest that traded: the engine wrote trading statistics (an insights-only algorithm writes none). */
export const traded = (b: TeamBacktest) => !!stats(b)["End Equity"];
export const runPath = (name: string, runId: string) => `/strategy/${encodeURIComponent(name)}/backtests/${runId}`;
const runParams = (b: TeamBacktest) => params(((b.params as { params?: Record<string, unknown> }).params) ?? {});
const tone = (v: string | undefined) => (!v ? undefined : v.startsWith("-") || v.startsWith("−") ? "down" : "up");

export function runSpan(b: TeamBacktest): string {
  const p = b.params as { start?: string | null; end?: string | null };
  return `${p.start ? day(p.start) : "set in the algorithm"} → ${p.end ? day(p.end) : "last day"}`;
}

/** Who started it: the member for a cloud run, "laptop" for `ql backtest`. */
const by = (b: TeamBacktest) => (b.place === "cloud" ? b.requested_by ?? "—" : "laptop");
export function WherePill({ place }: { place: string }) {
  return <Pill tone={place === "cloud" ? "accent" : "muted"}>{place === "cloud" ? "Cloud" : "Laptop"}</Pill>;
}

/** Equity curves of the given backtests on one chart; the benchmark (SPY) comes from the first one. */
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
  return (
    <Lines
      title="Equity of recent backtests"
      note={
        <>
          Starts at 1; dashed = SPY ·{" "}
          <Link to={`/strategy/${encodeURIComponent(name)}/backtests`} className="c-accent-ink">
            Pick which →
          </Link>
        </>
      }
      size="lg"
      data={data}
      yFormat={(v) => `${((v - 1) * 100).toFixed(0)}%`}
      lines={[...runs.map((r) => ({ key: r.run_id, name: `${runParams(r)} · ${day(r.started_at)}` })), { key: "benchmark", name: "SPY", dashed: true }]}
    />
  );
}

function Overview({ d }: { d: TeamStrategyDetail }) {
  const name = d.strategy.name;
  const [sp] = useSearchParams();
  const latest = d.backtests.find((b) => b.status === "completed");
  const asked = (sp.get("ids") ?? "").split(",").filter(Boolean);
  const curves = asked.length
    ? d.backtests.filter((b) => asked.includes(b.run_id) && b.has_curve)
    : d.backtests.filter((b) => b.has_curve).slice(0, 2);
  const s = latest ? stats(latest) : {};
  const cloud = d.backtests.filter((b) => b.place === "cloud").length;
  return (
    <div className="cx-main-aside grid-main-aside">
      <div className="cx-stack">
        <Panel flush>
          <PanelHead
            title="Latest backtest"
            note={latest && <span className="num">{runSpan(latest)} · {runParams(latest)} · {by(latest)} · {day(latest.started_at)}</span>}
          >
            {latest && (
              <Link to={runPath(name, latest.run_id)} className="c-accent-ink">
                Open result →
              </Link>
            )}
          </PanelHead>
          {!latest ? (
            <Empty>No finished backtest yet. Press Run backtest above, or run one on your machine: uv run ql backtest {name}</Empty>
          ) : traded(latest) ? (
            <KpiStrip columns={5}>
              <KpiCell label="Net profit" value={s["Total Return"] ?? "—"} tone={tone(s["Total Return"])} sub={s["Benchmark Return"] && `SPY ${s["Benchmark Return"]}`} />
              <KpiCell label="Annual return" value={s["Annual Return"] ?? "—"} tone={tone(s["Annual Return"])} sub={s["Benchmark Annual Return"] && `SPY ${s["Benchmark Annual Return"]}`} />
              <KpiCell label="Sharpe" value={s["Sharpe Ratio"] ?? "—"} />
              <KpiCell label="Max drawdown" value={s["Max Drawdown"] ?? "—"} tone="down" />
              <KpiCell label="Orders" value={s["Fills"] ?? "—"} />
            </KpiStrip>
          ) : (
            <Empty>
              This strategy places no orders (insights only), so its backtests have no trading statistics or equity.
              {s["Insight Days"] ? ` The latest one issued insights on ${s["Insight Days"]} days: ` : " "}
              <Link to={runPath(name, latest.run_id)} className="c-accent-ink">open it</Link> to see them.
            </Empty>
          )}
        </Panel>
        {curves.length > 0 ? (
          <Curves name={name} runs={curves} />
        ) : (
          <Panel flush>
            <PanelHead title="Equity of recent backtests" />
            <Empty>{latest && !traded(latest) ? "No equity curves: an insights-only strategy never holds positions." : "No backtest with an equity curve yet."}</Empty>
          </Panel>
        )}
        <Panel flush>
          <PanelHead title="Recent backtests">
            {d.backtests.length > 5 && <Link to={`/strategy/${encodeURIComponent(name)}/backtests`} className="c-accent-ink">All {d.backtests.length} →</Link>}
          </PanelHead>
          <DataTable
            rows={d.backtests.slice(0, 5)}
            rowKey={(b) => b.run_id}
            scroll
            empty="No backtests yet."
            cols={[
              { key: "status", title: "Status", width: 110, sort: false, render: (b) => <Link to={runPath(name, b.run_id)}><RunStatus status={b.status} /></Link> },
              { key: "span", title: "Period", sort: false, render: (b) => <Link to={runPath(name, b.run_id)} className="num">{runSpan(b)}</Link> },
              { key: "params", title: "Params", sort: false, render: (b) => <span className="num">{runParams(b)}</span> },
              { key: "by", title: "By", sort: false, render: (b) => <span className="ui-nw">{by(b)} <span className="ui-meta">· {b.place === "cloud" ? "cloud" : "laptop"}</span></span> },
              { key: "net", title: "Net profit", num: true, sort: false, render: (b) => stats(b)["Total Return"] ?? "—" },
              { key: "sharpe", title: "Sharpe", num: true, sort: false, render: (b) => stats(b)["Sharpe Ratio"] ?? "—" },
              { key: "started_at", title: "Started", num: true, sort: false, render: (b) => <span className="ui-meta">{time(b.started_at)}</span> },
            ]}
          />
        </Panel>
      </div>
      <div className="cx-stack">
        <Panel>
          <PanelHead as="div" title="About" />
          <dl className="cx-kv" style={{ gridTemplateColumns: "110px minmax(0, 1fr)", padding: "12px 0 0" }}>
            <dt>Name</dt>
            <dd className="num">{name}</dd>
            <dt>Live</dt>
            <dd>{d.strategy.live ? <Pill tone="accent">Live: writes a result every day</Pill> : <Pill tone="muted">Backtest only</Pill>}</dd>
            {d.strategy.version && (
              <>
                <dt>Version</dt>
                <dd className="num">{d.strategy.version}</dd>
              </>
            )}
            <dt>Author</dt>
            <dd>{d.strategy.owner ?? "— (not registered with ql new)"}</dd>
            <dt>Registered</dt>
            <dd className="num">{d.strategy.created_at ? day(d.strategy.created_at) : "—"}</dd>
            <dt>Parameters</dt>
            <dd className="num">{d.code ? params(d.code.parameters) : "—"}</dd>
            <dt>Cash</dt>
            <dd className="num">{d.code ? `${dollars(d.code.cash)}${d.code.cash_set ? "" : " (engine default)"}` : "—"}</dd>
            <dt>Benchmark</dt>
            <dd className="num">{d.code?.benchmark ?? "—"}</dd>
            <dt>Backtests</dt>
            <dd className="num">
              {d.backtests.length} <span className="ui-meta">({cloud} cloud, {d.backtests.length - cloud} laptop)</span>
            </dd>
          </dl>
        </Panel>
        <NewStrategyNote name={name} />
      </div>
    </div>
  );
}

/** How code reaches the site: git. Also the target of "+ New strategy" in the left nav. */
export function NewStrategyNote({ name }: { name?: string }) {
  return (
    <Panel>
      <h3 className="tu-note-t">Changing or adding a strategy</h3>
      <p className="tu-note">
        Code reaches the site through git. {name ? <>Change <span className="num">strategies/{name}/</span> on a branch, </> : "Work on a branch, "}
        open a PR into <span className="num">dev</span>; the cloud runs it once it is on <span className="num">main</span>. A new strategy starts with{" "}
        <span className="num">uv run ql new my_idea "My idea"</span>: it shows in the left list right away.
      </p>
    </Panel>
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
  const lines = q.data?.split("\n");
  return (
    <div className="cx-code-aside">
      <Panel flush>
        <PanelHead
          as="div"
          title={
            <span className="cx-inline">
              {code.files.map((f) => (
                <Chip key={f} pressed={f === file} onClick={() => setFile(f)}>
                  {f}
                </Chip>
              ))}
            </span>
          }
        >
          <span className="ui-meta">Read only · {lines ? `${int(lines.length)} lines · ` : ""}edit it in git</span>
        </PanelHead>
        {q.error ? <ErrorBox error={q.error} retry={q.reload} /> : !lines ? <Loading what="code" /> : <CodeLines lines={lines} />}
      </Panel>
      <div className="cx-stack">
        <Panel flush>
          <PanelHead title="Files" note={`${code.files.length}`} />
          <div className="cx-files">
            {code.files.map((f) => (
              <button key={f} type="button" aria-pressed={f === file} onClick={() => setFile(f)}>
                {f}
              </button>
            ))}
          </div>
        </Panel>
        <Panel>
          <h3 className="tu-note-t">Read only</h3>
          <p className="tu-note">
            This is <span className="num">{codeLabel(code.version)}</span>, the code a cloud backtest runs. To change it, edit it on a branch and open a PR.
            Editing here comes in a later version.
          </p>
          <a className="cx-btn" href={`${GITHUB}/strategies/${encodeURIComponent(name)}/${file}`} target="_blank" rel="noreferrer" style={{ display: "inline-flex", alignItems: "center", marginTop: 8 }}>
            Open on GitHub ↗
          </a>
        </Panel>
      </div>
    </div>
  );
}

type StatusFilter = "all" | "running" | "completed" | "failed";
function Backtests({ d }: { d: TeamStrategyDetail }) {
  const me = useMe();
  const nav = useNavigate();
  const name = d.strategy.name;
  const [status, setStatus] = useState<StatusFilter>("all");
  const [mine, setMine] = useState(false);
  const [where, setWhere] = useState<"both" | "cloud" | "local">("both");
  const [picked, setPicked] = useState<string[]>([]);
  const rows = d.backtests.filter(
    (b) =>
      (status === "all" || (status === "running" ? b.status === "running" || b.status === "queued" : b.status === status)) &&
      (!mine || (b.requested_by ?? "") === (me?.email ?? "")) &&
      (where === "both" || (where === "cloud") === (b.place === "cloud")),
  );
  const toggle = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id]));
  const chips = <T extends string>(value: T, set: (v: T) => void, options: [T, string][]) =>
    options.map(([k, label]) => (
      <Chip key={k} pressed={value === k} onClick={() => set(k)}>
        {label}
      </Chip>
    ));
  return (
    <div className="cx-stack">
      <div className="cx-toolbar">
        <div className="cx-stack-sm">
          <span className="ui-meta">Status</span>
          <div className="cx-inline">{chips(status, setStatus, [["all", "All"], ["running", "Running"], ["completed", "Completed"], ["failed", "Failed"]])}</div>
        </div>
        <div className="cx-stack-sm">
          <span className="ui-meta">Started by</span>
          <div className="cx-inline">{chips(mine ? "me" : "any", (v) => setMine(v === "me"), [["any", "Anyone"], ["me", "Me"]])}</div>
        </div>
        <div className="cx-stack-sm">
          <span className="ui-meta">Where</span>
          <div className="cx-inline">{chips(where, setWhere, [["both", "Both"], ["cloud", "Cloud"], ["local", "Laptop"]])}</div>
        </div>
        <span className="cx-grow" />
        <Button kind="primary" disabled={picked.length < 2} onClick={() => nav(`/strategy/${encodeURIComponent(name)}?ids=${picked.join(",")}`)}>
          Compare {picked.length || ""} →
        </Button>
      </div>
      <DataTable
        rows={rows}
        rowKey={(b) => b.run_id}
        scroll
        empty={`No backtests here. Press Run backtest, or run one locally: uv run ql backtest ${name}`}
        foot={<span>{int(rows.length)} of {int(d.backtests.length)} backtests · tick two or more with an equity curve to compare them</span>}
        cols={[
          {
            key: "pick",
            title: "",
            width: 36,
            sort: false,
            render: (b) => (
              <input type="checkbox" aria-label="Compare this backtest" disabled={!b.has_curve} checked={picked.includes(b.run_id)} onChange={() => toggle(b.run_id)} />
            ),
          },
          { key: "status", title: "Status", width: 110, render: (b) => <Link to={runPath(name, b.run_id)}><RunStatus status={b.status} /></Link> },
          { key: "span", title: "Period", sort: false, render: (b) => <Link to={runPath(name, b.run_id)} className="num">{runSpan(b)}</Link> },
          { key: "params", title: "Params", sort: false, render: (b) => <span className="num">{runParams(b)}</span> },
          { key: "by", title: "Started by", sort: false, render: (b) => by(b) },
          { key: "place", title: "Where", width: 80, render: (b) => <WherePill place={b.place} /> },
          { key: "net", title: "Net profit", num: true, sort: false, render: (b) => <span className={tone(stats(b)["Total Return"]) === "down" ? "c-down" : undefined}>{stats(b)["Total Return"] ?? "—"}</span> },
          { key: "sharpe", title: "Sharpe", num: true, sort: false, render: (b) => stats(b)["Sharpe Ratio"] ?? "—" },
          { key: "mdd", title: "Max DD", num: true, sort: false, render: (b) => stats(b)["Max Drawdown"] ?? "—" },
          { key: "took", title: "Took", num: true, sort: false, render: (b) => <span className="ui-meta">{duration(b.started_at, b.finished_at)}</span> },
          { key: "started_at", title: "Started", num: true, render: (b) => <span className="ui-meta">{time(b.started_at)}</span> },
        ]}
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
                <>
                  <h1 className="page-title cx-inline">
                    {d.strategy.title || d.strategy.name}
                    {live ? <Pill tone="accent">Live</Pill> : <Pill tone="muted">Backtest only</Pill>}
                  </h1>
                  <p className="ph-lede">{d.strategy.description || "(No description yet)"}</p>
                </>
              }
              meta={
                <span className="cx-inline ui-meta">
                  <span>
                    Author <b className="c-text">{d.strategy.owner ?? "—"}</b>
                  </span>
                  <span>
                    Registered <span className="num">{d.strategy.created_at ? day(d.strategy.created_at) : "—"}</span>
                  </span>
                  <span>
                    Code <span className="num">strategies/{d.strategy.name}/</span> at <span className="num">{codeLabel(d.code?.version)}</span>
                  </span>
                </span>
              }
              figures={canRun && d.code ? <RunBacktestButton name={d.strategy.name} title={d.strategy.title || d.strategy.name} code={d.code} autoOpen={sp.get("run") === "1"} /> : undefined}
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
