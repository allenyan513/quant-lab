/** One strategy, the unit of work (strategies/<name>/; a strategy = a project = an algorithm), laid out as on the approved canvas
 * (https://claude.ai/artifact/33NZcnhRoKQHHbYt5SVA2e, 2026-12-01). The folder name is the strategy's name: no display title.
 * Only the breadcrumbs and the tab strip sit on top; the tab below fills the window and its panels scroll inside (.cx-page-fill). Tabs:
 *    Code         (the default) left: the file's code (read only, this server's code = main); right: the files, About (config.json and
 *                 main.py: description, author, parameters, cash, benchmark, and whether outputs / paper / live trade are on), read only
 *    Backtests    the latest backtest's KPIs and the equity of the ticked backtests (?ids=; none ticked = the latest one), then the table
 *    Paper trade  not built yet: says so, what it will show, and its section in config.json
 *    Live trade   not built yet: the same
 *    Outputs      the daily result files (results/<name>/<date>.json; was "Daily results"), ?day= picks a day; right: config.json's outputs
 * Backtests run on laptops (uv run ql backtest <name>) and show up here; the site runs none (2026-11-29). One backtest opens at
 * /strategy/<name>/backtests/<runId> (BacktestDetail). Old addresses: /results goes to /outputs, and the old Overview's ?ids= / ?day= to
 * Backtests / Outputs. An insights-only strategy (no orders) has no trading statistics or equity: its blocks say so instead of showing dashes. */
import { useMemo, useState } from "react";
import { Link, Navigate, useParams, useSearchParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { InsightRow, ResultFile, ResultIndex, StrategyConfig, TeamBacktest, TeamCurves, TeamStrategyDetail } from "../api/types";
import { Lines } from "../charts";
import { CodeView } from "../components/CodeView";
import { DataTable, ErrorBox, fieldStyle, Load, RunStatus } from "../components/console";
import { useMe } from "../components/me";
import { Breadcrumbs, TabStrip } from "../design/public-chrome";
import { Chip, Empty, KpiCell, KpiStrip, Loading, Panel, PanelHead, Pill } from "../design/ui";
import { codeLabel, day, dollars, duration, int, num, params, time } from "../lib/format";

const TABS = ["code", "backtests", "paper-trade", "live-trade", "outputs"] as const;
type Tab = (typeof TABS)[number];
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

/** A backtest of code that differs from this site's strategies/<name>/ (its fingerprint, summary.code): run from a branch or a working copy
 * not merged here; or on a changed engine (fill rules or statistics: engine_standard). Shown, but flagged (Allen 2026-11-29). */
function OtherCode({ b }: { b: TeamBacktest }) {
  const why = [
    b.code_same === false && "the strategy's code differs from this site's copy (another branch or unmerged changes)",
    b.engine_standard === false && "the engine's fill rules or statistics differ from this site's (quantlab/engine/brokerage.py, statistics.py)",
  ].filter(Boolean);
  return why.length ? (
    <span title={`This backtest is not comparable with the others: ${why.join("; ")}`}>
      <Pill tone="warn">Other code</Pill>
    </span>
  ) : null;
}

/** Who ran it: ql backtest records the git email (older runs: "laptop"). */
const by = (b: TeamBacktest) => b.requested_by ?? (b.place === "cloud" ? "cloud" : "laptop");

/** "daily · format 1 · 12m" for outputs that are on, else "off". */
const outputsLine = (c: StrategyConfig | null) => (c?.outputs.enabled ? `${c.outputs.schedule} · format ${c.outputs.format} · ${c.outputs.horizon ?? "—"}` : "off");

/** How code reaches the site: git. Also the target of "+ New strategy" in the left nav. */
export function NewStrategyNote({ name }: { name?: string }) {
  return (
    <Panel>
      <h3 className="tu-note-t">Changing or adding a strategy</h3>
      <p className="tu-note">
        A strategy is a folder in <span className="num">strategies/</span>, and the folder name is its name: the site lists the folders in its own
        code. A new one starts with <span className="num">uv run ql new my_idea</span> and shows on your laptop's site right away; it shows online once
        it is merged into <span className="num">main</span>. Backtest on your laptop with{" "}
        <span className="num">uv run ql backtest {name ?? "my_idea"}</span>: the result is saved online too, and shows there with the strategy.
      </p>
    </Panel>
  );
}

// -- Code --

function Code({ d }: { d: TeamStrategyDetail }) {
  const name = d.strategy.name;
  const code = d.code;
  const [file, setFile] = useState("main.py");
  const q = useApi<string>(code ? `/strategies/${encodeURIComponent(name)}/files/${file}` : null, { text: true });
  if (!code)
    return (
      <Panel flush>
        <Empty>strategies/{name}/ is not in this server's code.</Empty>
      </Panel>
    );
  const lines = q.data?.replace(/\n$/, "").split("\n");          // as CodeView counts them: a final newline is not a line
  return (
    <div className="cx-fill-row">
      <div className="cx-fill-grow">
        <Panel flush>
          <PanelHead as="div" title={<span className="num">{file}</span>}>
            <span className="ui-meta">Read only · {lines ? `${int(lines.length)} lines · ` : ""}edit it in git</span>
          </PanelHead>
          {q.error ? <ErrorBox error={q.error} retry={q.reload} /> : q.data === undefined ? <Loading what="code" /> : <CodeView file={file} code={q.data} />}
        </Panel>
      </div>
      <div className="cx-fill-side">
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
        <About d={d} />
        <Panel>
          <h3 className="tu-note-t">Read only</h3>
          <p className="tu-note">
            This is <span className="num">{codeLabel(code.version)}</span>: this site's own copy (online that is main). To change it, edit it on a
            branch, backtest on your laptop and open a PR.
          </p>
          <a className="cx-btn" href={`${GITHUB}/strategies/${encodeURIComponent(name)}/${file}`} target="_blank" rel="noreferrer" style={{ display: "inline-flex", alignItems: "center", marginTop: 8 }}>
            Open on GitHub ↗
          </a>
        </Panel>
      </div>
    </div>
  );
}

/** What the old header card and Overview's About panel said: from config.json (engine/strategy_config.py) and main.py. */
function About({ d }: { d: TeamStrategyDetail }) {
  const s = d.strategy;
  const base = `/strategy/${encodeURIComponent(s.name)}`;
  return (
    <Panel flush>
      <PanelHead as="div" title="About" note="config.json and main.py" />
      {s.config_error && (
        <p className="tu-note c-down" style={{ padding: "12px 16px 0", margin: 0 }}>
          <Pill tone="down">config.json refused</Pill> {s.config_error}
        </p>
      )}
      <dl className="cx-kv" style={{ gridTemplateColumns: "100px minmax(0, 1fr)", padding: "12px 16px 16px" }}>
        <dt>Description</dt>
        <dd>{s.description || "—"}</dd>
        <dt>Author</dt>
        <dd>{s.owner ?? "—"}</dd>
        <dt>Code</dt>
        <dd className="num">{codeLabel(d.code?.version)}</dd>
        <dt>Parameters</dt>
        <dd className="num">{d.code ? params(d.code.parameters) : "—"}</dd>
        <dt>Cash</dt>
        <dd className="num">{d.code ? `${dollars(d.code.cash)}${d.code.cash_set ? "" : " (engine default)"}` : "—"}</dd>
        <dt>Benchmark</dt>
        <dd className="num">{d.code?.benchmark ?? "—"}</dd>
        <dt>Start</dt>
        <dd className="num">{d.code?.start ?? "—"}</dd>
        <dt>Outputs</dt>
        <dd>
          <Link to={`${base}/outputs`} className={d.config?.outputs.enabled ? "num c-accent-ink" : "ui-meta"}>
            {outputsLine(d.config)}
          </Link>
        </dd>
        <dt>Paper trade</dt>
        <dd className="ui-meta">{d.config?.paper_trade.enabled ? "on" : "off"}</dd>
        <dt>Live trade</dt>
        <dd className="ui-meta">{d.config?.live_trade.enabled ? "on" : "off"}</dd>
      </dl>
    </Panel>
  );
}

// -- Backtests --

/** Equity curves of the given backtests on one chart; the benchmark (SPY) comes from the first one. */
function Curves({ name, runs, ticked }: { name: string; runs: TeamBacktest[]; ticked: boolean }) {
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
      title={ticked ? "Equity of the ticked backtests" : "Equity of the latest backtest"}
      note={ticked ? "Starts at 1; dashed = SPY" : "Starts at 1; dashed = SPY · tick backtests below to compare them"}
      data={data}
      yFormat={(v) => `${((v - 1) * 100).toFixed(0)}%`}
      lines={[...runs.map((r) => ({ key: r.run_id, name: `${runParams(r)} · ${time(r.started_at)}` })), { key: "benchmark", name: "SPY", dashed: true }]}
    />
  );
}

function LatestKpis({ name, latest }: { name: string; latest: TeamBacktest | undefined }) {
  const s = latest ? stats(latest) : {};
  return (
    <Panel flush>
      <PanelHead
        title="Latest backtest"
        note={latest && <span className="cx-inline"><span className="num">{runSpan(latest)} · {runParams(latest)} · {by(latest)} · {day(latest.started_at)}</span><OtherCode b={latest} /></span>}
      >
        {latest && (
          <Link to={runPath(name, latest.run_id)} className="c-accent-ink">
            Open result →
          </Link>
        )}
      </PanelHead>
      {!latest ? (
        <Empty>No finished backtest yet. Run one on your laptop: uv run ql backtest {name}</Empty>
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
  );
}

type StatusFilter = "all" | "running" | "completed" | "failed";
function Backtests({ d }: { d: TeamStrategyDetail }) {
  const me = useMe();
  const name = d.strategy.name;
  const [sp, setSp] = useSearchParams();
  const [status, setStatus] = useState<StatusFilter>("all");
  const [mine, setMine] = useState(false);
  const picked = (sp.get("ids") ?? "").split(",").filter(Boolean);
  const latest = d.backtests.find((b) => b.status === "completed");
  const curves = picked.length ? d.backtests.filter((b) => picked.includes(b.run_id) && b.has_curve) : d.backtests.filter((b) => b.has_curve).slice(0, 1);
  const rows = d.backtests.filter(
    (b) =>
      (status === "all" || (status === "running" ? b.status === "running" || b.status === "queued" : b.status === status)) &&
      (!mine || (b.requested_by ?? "") === (me?.email ?? "")),
  );
  const toggle = (id: string) => {
    const next = new URLSearchParams(sp);
    const ids = picked.includes(id) ? picked.filter((x) => x !== id) : [...picked, id];
    if (ids.length) next.set("ids", ids.join(","));
    else next.delete("ids");
    setSp(next, { replace: true });
  };
  const chips = <T extends string>(value: T, set: (v: T) => void, options: [T, string][]) =>
    options.map(([k, label]) => (
      <Chip key={k} pressed={value === k} onClick={() => set(k)}>
        {label}
      </Chip>
    ));
  return (
    <>
      <LatestKpis name={name} latest={latest} />
      {curves.length > 0 ? (
        <Curves name={name} runs={curves} ticked={picked.length > 0} />
      ) : (
        <Panel flush>
          <PanelHead title="Equity of the latest backtest" />
          <Empty>{latest && !traded(latest) ? "No equity curves: an insights-only strategy never holds positions." : "No backtest with an equity curve yet."}</Empty>
        </Panel>
      )}
      <div className="cx-toolbar">
        <div className="cx-inline">
          <span className="ui-meta">Status</span>
          {chips(status, setStatus, [["all", "All"], ["running", "Running"], ["completed", "Completed"], ["failed", "Failed"]])}
        </div>
        <div className="cx-inline">
          <span className="ui-meta">Started by</span>
          {chips(mine ? "me" : "any", (v) => setMine(v === "me"), [["any", "Anyone"], ["me", "Me"]])}
        </div>
      </div>
      <div className="cx-fill-grow">
        <DataTable
          rows={rows}
          rowKey={(b) => b.run_id}
          scroll
          empty={`No backtests here. Run one on your laptop: uv run ql backtest ${name}`}
          foot={<span>{int(rows.length)} of {int(d.backtests.length)} backtests · tick the ones with an equity curve to compare them above</span>}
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
            { key: "status", title: "Status", width: 150, render: (b) => <span className="cx-inline"><Link to={runPath(name, b.run_id)}><RunStatus status={b.status} /></Link><OtherCode b={b} /></span> },
            { key: "span", title: "Period", sort: false, render: (b) => <Link to={runPath(name, b.run_id)} className="num">{runSpan(b)}</Link> },
            { key: "params", title: "Params", sort: false, render: (b) => <span className="num">{runParams(b)}</span> },
            { key: "by", title: "Started by", sort: false, render: (b) => by(b) },
            { key: "net", title: "Net profit", num: true, sort: false, render: (b) => <span className={tone(stats(b)["Total Return"]) === "down" ? "c-down" : undefined}>{stats(b)["Total Return"] ?? "—"}</span> },
            { key: "sharpe", title: "Sharpe", num: true, sort: false, render: (b) => stats(b)["Sharpe Ratio"] ?? "—" },
            { key: "mdd", title: "Max DD", num: true, sort: false, render: (b) => stats(b)["Max Drawdown"] ?? "—" },
            { key: "took", title: "Took", num: true, sort: false, render: (b) => <span className="ui-meta">{duration(b.started_at, b.finished_at)}</span> },
            { key: "started_at", title: "Started", num: true, render: (b) => <span className="ui-meta">{time(b.started_at)}</span> },
          ]}
        />
      </div>
    </>
  );
}

// -- Paper trade, Live trade: not built yet --

const NOT_BUILT = {
  "paper-trade": {
    key: "paper_trade",
    title: "Paper trading",
    what: "Paper trading will run this strategy every trading day against a simulated broker, with the same fill rules, fees and slippage as a backtest, and keep its cash, positions and orders from one day to the next. Nothing real is bought or sold.",
    later: "Its other fields (starting cash, start day) come with the feature itself, not before.",
    blocks: [
      ["Equity since start", "One line per day against SPY, from the day it was switched on"],
      ["Positions", "What it holds now: shares, cost, value, weight"],
      ["Orders by day", "What it bought and sold each day, at what fill"],
    ],
  },
  "live-trade": {
    key: "live_trade",
    title: "Live trading",
    what: "Live trading will send this strategy's orders to a real brokerage account. It comes after paper trading has run long enough to trust, and only Allen can switch it on.",
    later: "Broker and account fields come with the feature. Credentials never go in config.json.",
    blocks: [
      ["Account", "Broker, account value, cash, and whether it is connected"],
      ["Positions", "As the broker reports them, next to what the strategy wants"],
      ["Orders", "Sent, filled, rejected; real fills against paper fills"],
    ],
  },
} as const;

function NotBuilt({ name, mode }: { name: string; mode: keyof typeof NOT_BUILT }) {
  const m = NOT_BUILT[mode];
  return (
    <div className="cx-fill-row">
      <Panel>
        <div className="cx-stack">
          <div className="cx-stack-sm">
            <span>
              <Pill tone="muted">Off</Pill>
            </span>
            <h2 className="ui-ph-t">
              {m.title} is not set up for <span className="num">{name}</span>
            </h2>
            <p className="tu-note">{m.what}</p>
            <p className="tu-note">
              Not built yet. Until it is, <span className="num">{m.key}.enabled</span> must stay <span className="num">false</span>: the site refuses a
              config that turns it on.
            </p>
          </div>
          <span className="ui-meta">What this tab will show once it runs</span>
          <div className="cx-grid-3">
            {m.blocks.map(([t, s]) => (
              <div key={t} className="cx-dashed">
                <b>{t}</b>
                <span className="ui-meta">{s}</span>
              </div>
            ))}
          </div>
        </div>
      </Panel>
      <div className="cx-fill-side">
        <Panel flush>
          <PanelHead title="In config.json" />
          <CodeView file="config.json" code={`"${m.key}": {\n  "enabled": false\n}`} />
          <p className="tu-note" style={{ padding: "12px 16px" }}>
            {m.later}
          </p>
        </Panel>
      </div>
    </div>
  );
}

// -- Outputs --

const DIRECTION: Record<InsightRow["direction"], { label: string; tone: "up" | "down" | "muted" }> = {
  up: { label: "Up", tone: "up" },
  down: { label: "Down", tone: "down" },
  flat: { label: "Flat", tone: "muted" },
};

/** The daily result files, the latest or the day in ?day= (the picker lists every day in
 * results/<name>/index.json); right: the outputs section of config.json and how others read the files. */
function Outputs({ d }: { d: TeamStrategyDetail }) {
  const name = d.strategy.name;
  const on = !!d.config?.outputs.enabled;
  const [sp, setSp] = useSearchParams();
  const index = useApi<ResultIndex>(`/team/strategies/${encodeURIComponent(name)}/results`);
  const days = index.data?.days ?? [];
  const picked = sp.get("day") ?? index.data?.latest ?? days[days.length - 1] ?? null;
  const q = useApi<ResultFile>(picked ? `/team/strategies/${encodeURIComponent(name)}/results/${picked}` : null);
  const pick = (x: string) => {
    const next = new URLSearchParams(sp);
    if (x === index.data?.latest) next.delete("day");
    else next.set("day", x);
    setSp(next, { replace: true });
  };
  const none = index.error?.status === 404;
  return (
    <div className="cx-fill-row">
      <div className="cx-page-body">
        <Panel flush>
          <PanelHead title={picked && picked === index.data?.latest ? "Latest output" : "Output"} note={picked ? <span className="num">results/{name}/{picked}.json</span> : undefined}>
            {index.data && (
              <select value={picked ?? ""} onChange={(e) => pick(e.target.value)} style={fieldStyle} aria-label="Result day">
                {[...index.data.days].reverse().map((x) => (
                  <option key={x}>{x}</option>
                ))}
              </select>
            )}
          </PanelHead>
          {none && (
            <Empty>
              {on
                ? `No result written yet. The daily pipeline writes results/${name}/<date>.json after the US close.`
                : `Outputs are off for ${name}: nothing is written. Turn them on with "outputs": {"enabled": true, ...} in its config.json.`}
            </Empty>
          )}
          {index.error && !none && <ErrorBox error={index.error} retry={index.reload} />}
        </Panel>
        {!none && picked && (q.error?.status === 404 ? <Panel flush><Empty>No result for {picked}.</Empty></Panel> : <Load q={q} what="result">{(r) => <ResultBody r={r} />}</Load>)}
      </div>
      <div className="cx-fill-side">
        <Panel flush>
          <PanelHead as="div" title="Export" note="config.json · outputs" />
          <dl className="cx-kv" style={{ gridTemplateColumns: "90px minmax(0, 1fr)", padding: "12px 16px 16px" }}>
            <dt>Status</dt>
            <dd>{on ? <Pill tone="up">On</Pill> : <Pill tone="muted">Off</Pill>}</dd>
            {on && d.config && (
              <>
                <dt>Schedule</dt>
                <dd>
                  <span className="num">{d.config.outputs.schedule}</span> · each trading day after the US close
                </dd>
                <dt>Format</dt>
                <dd className="num">{d.config.outputs.format}</dd>
                <dt>Horizon</dt>
                <dd className="num">{d.config.outputs.horizon}</dd>
                <dt>Version</dt>
                <dd className="num">{d.strategy.version ?? "—"}</dd>
              </>
            )}
            <dt>Path</dt>
            <dd className="num">results/{name}/&lt;date&gt;.json</dd>
            <dt>Written</dt>
            <dd>{index.data ? <><span className="num">{int(index.data.days.length)}</span> days · latest <span className="num">{index.data.latest}</span></> : "none"}</dd>
          </dl>
        </Panel>
        <Panel>
          <h3 className="tu-note-t">Reading it from outside</h3>
          <p className="tu-note">
            Anyone with the read-only token gets a day with GET <span className="num">/files/results/{name}/&lt;date&gt;.json</span>;{" "}
            <span className="num">index.json</span> says which days exist. A written day never changes.
          </p>
        </Panel>
      </div>
    </div>
  );
}

function ResultBody({ r }: { r: ResultFile }) {
  const n = (x: InsightRow["direction"]) => r.insights.filter((i) => i.direction === x).length;
  return (
    <>
      <KpiStrip columns={4}>
        <KpiCell label="As of" value={r.as_of} sub={`Data through ${r.data_through ?? "—"}`} />
        <KpiCell label="Version" value={r.version ?? "—"} sub={r.horizon || undefined} />
        <KpiCell label="Insights" value={int(r.insights.length)} sub={`${int(n("up"))} up · ${int(n("down"))} down · ${int(n("flat"))} flat`} />
        <KpiCell label="Generated" value={time(r.generated_at)} sub={<span className="num">{r.code_version ?? "—"}</span>} />
      </KpiStrip>
      <div className="cx-fill-grow">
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
      </div>
    </>
  );
}

// -- The page --

export default function TeamStrategy() {
  const { name = "", tab: raw } = useParams();
  const [sp] = useSearchParams();
  const q = useApi<TeamStrategyDetail>(`/team/strategies/${encodeURIComponent(name)}`, { refresh: 15 });
  const base = `/strategy/${encodeURIComponent(name)}`;
  // old addresses: /results was Daily results; the old Overview took ?ids= (compare) and ?day= (a result day)
  if (raw === "results") return <Navigate to={`${base}/outputs${sp.toString() ? `?${sp}` : ""}`} replace />;
  if (!raw && sp.get("day")) return <Navigate to={`${base}/outputs?${sp}`} replace />;
  if (!raw && sp.get("ids")) return <Navigate to={`${base}/backtests?${sp}`} replace />;
  const tab: Tab = TABS.includes(raw as Tab) ? (raw as Tab) : "code";
  return (
    <div className="cx-page-fill">
      <div className="cx-page-head">
        <Breadcrumbs items={[{ label: "Strategies" }, { label: <span className="num">{name}</span> }]} />
        <TabStrip
          items={[
            { key: "code", href: base, label: "Code", on: tab === "code" },
            { key: "backtests", href: `${base}/backtests`, label: "Backtests", count: q.data?.backtests.length, on: tab === "backtests" },
            { key: "paper-trade", href: `${base}/paper-trade`, label: "Paper trade", on: tab === "paper-trade" },
            { key: "live-trade", href: `${base}/live-trade`, label: "Live trade", on: tab === "live-trade" },
            { key: "outputs", href: `${base}/outputs`, label: "Outputs", on: tab === "outputs" },
          ]}
        />
      </div>
      <div className="cx-page-body">
        <Load q={q} what="strategy">
          {(d) => (
            <>
              {tab === "code" && <Code d={d} />}
              {tab === "backtests" && <Backtests d={d} />}
              {(tab === "paper-trade" || tab === "live-trade") && <NotBuilt name={name} mode={tab} />}
              {tab === "outputs" && <Outputs d={d} />}
            </>
          )}
        </Load>
      </div>
    </div>
  );
}
