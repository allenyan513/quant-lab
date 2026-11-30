/** One backtest, under its strategy (/strategy/<name>/backtests/<runId>; the old /backtests/<runId> shows the same page), laid out as on the
 * approved canvas (https://claude.ai/artifact/9v4sqqhavZwnga1LmpMywU, artboards 6a, 6b, 7). Three states:
 *    queued / running   left: the four steps with a progress bar (the algorithm's date), the log placeholder; right: the run, Cancel (later)
 *    failed             left: the error, where it stopped in the strategy's code, the log; right: the run, other ways a run fails
 *    completed          headline KPIs, then tabs (?tab=) Overview (equity vs SPY, drawdown, returns by year | statistics, the run),
 *                       Orders (the fills, trades.csv), Log, Code (the strategy's code on main)
 * An insights-only algorithm (no orders) has no trading statistics: its Overview shows the algorithm's own charts and the daily insights. */
import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useParams, useSearchParams } from "react-router-dom";
import { api } from "../api/client";
import { useApi } from "../api/hooks";
import type { Backtest, Charts, Evaluation, InsightDay, InsightRow, Log, Orders, TeamStrategies } from "../api/types";
import { Lines } from "../charts";
import { Button, CodeLines, DataTable, ErrorBox, fieldStyle, Load } from "../components/console";
import { EvaluationCharts } from "../components/Conclusion";
import { Breadcrumbs, HeadAction, PageHead, PageSection, TabStrip } from "../design/public-chrome";
import { Bar, Chip, Empty, KpiCell, KpiStrip, Loading, Panel, PanelHead, Pill } from "../design/ui";
import { codeLabel, day, dollars, duration, int, num, params, time } from "../lib/format";

const DONE = ["completed", "failed"];
const STATUS_WORD: Record<string, string> = { queued: "Queued", running: "Running", completed: "Succeeded", failed: "Failed" };
type Tab = "overview" | "orders" | "log" | "code";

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
    who: cloud ? x?.requested_by ?? "—" : "laptop",
    error: r?.error ?? x?.error ?? null,
  };
}
type Facts = ReturnType<typeof facts>;

export default function BacktestDetail() {
  const { runId } = useParams();
  const [done, setDone] = useState(false);
  const [now, setNow] = useState(() => new Date().toISOString());
  const q = useApi<Backtest>(`/backtests/${runId}`, { refresh: done ? 0 : 5 });
  const team = useApi<TeamStrategies>("/team/strategies");             // the display title (the left nav loads the same list)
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
        const title = team.data?.strategies.find((s) => s.name === f.name)?.title || f.name;
        const took = duration(f.started, f.finished ?? (done ? null : now));
        const pill = `${STATUS_WORD[f.status] ?? f.status} · ${f.status === "failed" ? "after " : ""}${took}`;
        return (
          <>
            <PageHead
              crumbs={
                <Breadcrumbs
                  items={[
                    { label: "Strategies" },
                    { href: base, label: <span className="num">{f.name}</span> },
                    { href: `${base}/backtests`, label: "Backtests" },
                    { label: <span className="num">{b.run_id}</span> },
                  ]}
                />
              }
              title={
                <span className="cx-inline">
                  {title}
                  <Pill size="md" tone={f.status === "completed" ? "up" : f.status === "failed" ? "down" : f.status === "running" ? "accent" : "muted"}>
                    {pill}
                  </Pill>
                </span>
              }
              lede={
                <span className="num">
                  {f.period} · {f.params} · {codeLabel(f.code)} · by {f.who}
                  {f.cloud ? ", in the cloud" : ", on a laptop"}
                </span>
              }
              action={
                f.status === "completed" ? (
                  <span className="cx-inline">
                    <HeadAction href={`${base}/backtests`}>Compare</HeadAction>
                    <HeadAction href={`${base}?run=1`}>Run again</HeadAction>
                  </span>
                ) : f.status === "failed" ? (
                  <HeadAction href={`${base}?run=1`}>Run again with other settings</HeadAction>
                ) : (
                  <HeadAction href={base}>Back to strategy</HeadAction>
                )
              }
            />
            <PageSection pad="bottom">
              {f.status === "completed" ? (
                <Finished b={b} f={f} took={took} />
              ) : (
                <div className="cx-main-aside grid-main-aside">
                  <div className="cx-stack">{f.status === "failed" ? <Failure b={b} f={f} /> : <Progress b={b} />}</div>
                  <div className="cx-stack">
                    <RunPanel b={b} f={f} took={took} />
                    {f.status === "failed" ? (
                      <Panel>
                        <h3 className="tu-note-t">Other ways a run fails</h3>
                        <p className="tu-note">
                          “Timed out” — the cloud runner stops a run after 60 minutes: shorten the period. “Runner unavailable” — the runner did not
                          answer; nothing ran, try again.
                        </p>
                      </Panel>
                    ) : (
                      <Panel>
                        <Button disabled>Cancel run</Button>
                        <p className="ui-meta" style={{ margin: "8px 0 0" }}>
                          Cancel comes later. A run that passes 60 minutes stops by itself and shows as failed (timed out).
                        </p>
                      </Panel>
                    )}
                  </div>
                </div>
              )}
            </PageSection>
          </>
        );
      }}
    </Load>
  );
}

/** The run's facts: the right rail of every state. */
function RunPanel({ b, f, took }: { b: Backtest; f: Facts; took: string }) {
  return (
    <Panel>
      <PanelHead as="div" title="Run" />
      <dl className="cx-kv" style={{ gridTemplateColumns: "110px minmax(0, 1fr)", gap: "8px 12px", paddingTop: 12 }}>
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
        <dt>Requested by</dt>
        <dd>{f.who}</dd>
        <dt>Where</dt>
        <dd>
          {f.cloud ? (
            <>
              Cloud runner <span className="ui-meta">(read-only)</span>
            </>
          ) : (
            "A laptop (ql backtest)"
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
  const running = (x?.status ?? "queued") === "running";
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
              <b>Requested</b>
              <br />
              <span className="ui-meta">Checked: the strategy is on main, the period is within 20 years, you have no other run going</span>
            </span>
            <span className="num ui-meta">{time(x?.started_at)}</span>
          </li>
          <li>
            <span className="cx-step-mark" data-state={running ? "done" : "now"} aria-hidden>
              {running ? "✓" : "2"}
            </span>
            <span>
              <b>{running ? "Started on the cloud runner" : "Waiting for a runner"}</b>
              <br />
              <span className="ui-meta">{running ? "Read-only data and the code on main" : "Two backtests run at a time across the lab"}</span>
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
              <span className="ui-meta">Saved to the bucket; this page turns into the result</span>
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
      {b.has_log && <LogPanel runId={b.run_id} />}
    </>
  );
}

function Finished({ b, f, took }: { b: Backtest; f: Facts; took: string }) {
  const [sp] = useSearchParams();
  const path = useLocation().pathname;
  const tab = (["orders", "log", "code"].includes(sp.get("tab") ?? "") ? sp.get("tab") : "overview") as Tab;
  const stats = b.run?.statistics ?? {};
  const traded = !!stats["End Equity"];
  const orders = useApi<Orders>(`/backtests/${b.run_id}/orders?limit=1`);
  const log = useApi<Log>(b.has_log ? `/backtests/${b.run_id}/log?tail=1` : null);
  return (
    <div className="cx-stack">
      {traded && <Headline stats={stats} />}
      <TabStrip
        items={[
          { key: "overview", href: path, label: "Overview", on: tab === "overview" },
          { key: "orders", href: `${path}?tab=orders`, label: "Orders", count: orders.data?.total ?? null, on: tab === "orders" },
          { key: "log", href: `${path}?tab=log`, label: "Log", count: log.data?.total ?? null, on: tab === "log" },
          { key: "code", href: `${path}?tab=code`, label: "Code", on: tab === "code" },
        ]}
      />
      {tab === "overview" && (
        <div className="cx-main-aside grid-main-aside">
          <div className="cx-stack">
            {traded ? <TradingCharts runId={b.run_id} /> : <AlgoCharts runId={b.run_id} skip={[]} />}
            {traded && <AlgoCharts runId={b.run_id} skip={["Equity", "Drawdown"]} />}
            {b.has_evaluation && <Evals runId={b.run_id} />}
            {b.insight_days.length > 0 && <InsightDayPanel runId={b.run_id} days={b.insight_days} />}
          </div>
          <div className="cx-stack">
            <StatsTable stats={stats} />
            <RunPanel b={b} f={f} took={took} />
          </div>
        </div>
      )}
      {tab === "orders" && <OrdersPanel runId={b.run_id} />}
      {tab === "log" &&
        (b.has_log ? (
          <LogPanel runId={b.run_id} download />
        ) : (
          <Panel flush>
            <Empty>This run wrote no log.</Empty>
          </Panel>
        ))}
      {tab === "code" && <CodeTab name={f.name} used={f.code} />}
    </div>
  );
}

/** The headline statistics (the engine's statistics.py, as in run.json). The canvas's "win rate" is not computed by the engine: excess
 * annual return over SPY stands in its place. */
function Headline({ stats }: { stats: Record<string, string> }) {
  const s = (k: string) => stats[k] ?? "—";
  const sign = (k: string) => (stats[k]?.startsWith("-") ? "down" : stats[k] ? "up" : undefined);
  return (
    <KpiStrip columns={8}>
      <KpiCell size="sm" label="Equity" value={s("End Equity")} />
      <KpiCell size="sm" label="Net profit" value={s("Total Return")} tone={sign("Total Return")} sub={stats["Benchmark Return"] && `SPY ${stats["Benchmark Return"]}`} />
      <KpiCell size="sm" label="Annual return" value={s("Annual Return")} tone={sign("Annual Return")} sub={stats["Benchmark Annual Return"] && `SPY ${stats["Benchmark Annual Return"]}`} />
      <KpiCell size="sm" label="Sharpe" value={s("Sharpe Ratio")} sub={`volatility ${s("Annual Volatility")}`} />
      <KpiCell size="sm" label="Max drawdown" value={s("Max Drawdown")} tone="down" />
      <KpiCell size="sm" label="Excess annual" value={s("Excess Annual Return")} tone={sign("Excess Annual Return")} sub="vs SPY" />
      <KpiCell size="sm" label="Orders" value={s("Fills")} sub={`turnover ${s("Turnover (Annual)")}/yr`} />
      <KpiCell size="sm" label="Fees" value={s("Fees")} sub={`dividends ${s("Dividends")}`} />
    </KpiStrip>
  );
}

type Row = Record<string, unknown> & { x: string };
function rowsOf(series: Record<string, [string, number | null][]>): Row[] {
  const rows = new Map<string, Row>();
  for (const [s, points] of Object.entries(series)) for (const [d, v] of points) rows.set(d, { ...(rows.get(d) ?? { x: d }), [s]: v });
  return [...rows.values()].sort((a, b) => a.x.localeCompare(b.x));
}

/** Equity vs SPY (with a range), drawdown, and returns by year, from the engine's charts. */
function TradingCharts({ runId }: { runId: string }) {
  const q = useApi<Charts>(`/backtests/${runId}/charts`);
  const [range, setRange] = useState<"1y" | "5y" | "all">("all");
  const equity = useMemo(() => rowsOf(q.data?.charts.Equity ?? {}), [q.data]);
  const drawdown = useMemo(() => rowsOf(q.data?.charts.Drawdown ?? {}), [q.data]);
  if (!q.data) return <Loading what="charts" />;
  const last = equity.length ? equity[equity.length - 1].x : "";
  const cut = range === "all" || !last ? "" : `${Number(last.slice(0, 4)) - (range === "1y" ? 1 : 5)}${last.slice(4)}`;
  const shown = equity.filter((r) => r.x >= cut);
  return (
    <>
      <Lines
        title={
          <span className="cx-inline">
            Equity vs benchmark
            {(["1y", "5y", "all"] as const).map((k) => (
              <Chip key={k} pressed={range === k} onClick={() => setRange(k)}>
                {k === "all" ? "All" : k}
              </Chip>
            ))}
          </span>
        }
        note="Starts at 1; dashed = SPY (total return)"
        data={shown}
        size="lg"
        lines={[
          { key: "Strategy", name: "Strategy" },
          { key: "Benchmark", name: "SPY", dashed: true },
        ]}
      />
      <Lines title="Drawdown" note="From the running peak" data={drawdown} size="sm" yFormat={(v) => `${(v * 100).toFixed(0)}%`} lines={[{ key: "Strategy", name: "Drawdown" }]} />
      <YearlyReturns equity={equity} />
    </>
  );
}

/** Returns by year, strategy and SPY, from the equity curve: the last value of each year over the last of the year before. */
function YearlyReturns({ equity }: { equity: Row[] }) {
  const years = useMemo(() => {
    const end = new Map<string, Row>();
    for (const r of equity) end.set(r.x.slice(0, 4), r);
    const out: { year: string; s: number | null; b: number | null }[] = [];
    let prev: Row | undefined = equity[0];
    for (const [year, r] of end) {
      const ret = (k: string) => (prev && typeof prev[k] === "number" && typeof r[k] === "number" ? (r[k] as number) / (prev[k] as number) - 1 : null);
      out.push({ year, s: ret("Strategy"), b: ret("Benchmark") });
      prev = r;
    }
    return out;
  }, [equity]);
  if (!years.length) return null;
  const pct = (v: number | null) => (v === null ? "—" : `${v >= 0 ? "+" : "−"}${Math.abs(v * 100).toFixed(1)}%`);
  return (
    <DataTable
      head={<PanelHead title="Returns by year" note="strategy vs SPY" />}
      rows={years}
      rowKey={(y) => y.year}
      scroll
      cols={[
        { key: "year", title: "Year", render: (y) => <span className="num">{y.year}</span> },
        { key: "s", title: "Strategy", num: true, render: (y) => <span className={y.s !== null && y.s < 0 ? "c-down" : "c-up"}>{pct(y.s)}</span> },
        { key: "b", title: "SPY", num: true, render: (y) => <span className="ui-meta">{pct(y.b)}</span> },
        { key: "x", title: "Excess", num: true, sort: false, render: (y) => (y.s === null || y.b === null ? "—" : pct(y.s - y.b)) },
      ]}
    />
  );
}

function StatsTable({ stats }: { stats: Record<string, string> }) {
  const rows = Object.entries(stats);
  if (!rows.length) return null;
  return (
    <Panel flush>
      <PanelHead title="Statistics" />
      <table>
        <tbody>
          {rows.map(([k, v]) => (
            <tr key={k}>
              <td className="ui-tdl">{k}</td>
              <td className="ui-td ui-tdn num">{v}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}

function download(name: string, text: string, type: string) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

function OrdersPanel({ runId }: { runId: string }) {
  const PAGE = 100;
  const [offset, setOffset] = useState(0);
  const [symbol, setSymbol] = useState("");
  const sym = symbol.trim();
  const filter = sym ? `&symbol=${encodeURIComponent(sym)}` : "";
  const q = useApi<Orders>(`/backtests/${runId}/orders?limit=${PAGE}&offset=${offset}${filter}`);
  const csv = async () => {
    const all = await api<Orders>(`/backtests/${runId}/orders?limit=5000${filter}`);
    const lines = ["day,symbol,quantity,price,value,fee,tag", ...all.orders.map((o) => [o.day, o.symbol, o.quantity, o.price, (o.quantity ?? 0) * (o.price ?? 0), o.fee, o.tag].join(","))];
    download(`orders-${runId}.csv`, lines.join("\n"), "text/csv");
  };
  return (
    <Load q={q} what="orders">
      {(o) => (
        <DataTable
          rows={o.orders}
          rowKey={(_x, i) => `${offset + i}`}
          scroll
          head={
            <PanelHead title="Orders" note="fills at the open after the order">
              <input
                aria-label="Filter orders by symbol"
                placeholder="Symbol"
                value={symbol}
                onChange={(e) => {
                  setSymbol(e.target.value);
                  setOffset(0);
                }}
                style={{ ...fieldStyle, width: 140 }}
              />
              <Button onClick={csv}>Download CSV</Button>
            </PanelHead>
          }
          empty={sym ? `No orders for ${sym}.` : "This backtest placed no orders (an insights-only algorithm)."}
          cols={[
            { key: "day", title: "Time", width: 110, render: (x) => <span className="num">{x.day}</span> },
            { key: "symbol", title: "Symbol", width: 90, render: (x) => <span className="num fw6">{x.symbol}</span> },
            { key: "side", title: "Side", width: 70, sort: false, render: (x) => ((x.quantity ?? 0) >= 0 ? <Pill tone="up">Buy</Pill> : <Pill tone="down">Sell</Pill>) },
            { key: "quantity", title: "Quantity", num: true, width: 100, render: (x) => num(x.quantity, 0) },
            { key: "price", title: "Fill price", num: true, width: 100, render: (x) => num(x.price, 2) },
            { key: "value", title: "Value", num: true, width: 130, sort: false, render: (x) => dollars((x.quantity ?? 0) * (x.price ?? 0)) },
            { key: "fee", title: "Fee", num: true, width: 80, render: (x) => num(x.fee, 2) },
            { key: "status", title: "Status", width: 80, sort: false, render: () => "Filled" },
            { key: "tag", title: "Tag", render: (x) => <span className="ui-meta">{x.tag}</span> },
          ]}
          foot={
            <span className="cx-inline">
              <span>
                {int(o.orders.length ? offset + 1 : 0)}–{int(offset + o.orders.length)} of {int(o.total)} orders
              </span>
              <span className="cx-grow" />
              {offset > 0 && <Chip onClick={() => setOffset(Math.max(0, offset - PAGE))}>← Newer</Chip>}
              {offset + PAGE < o.total && <Chip onClick={() => setOffset(offset + PAGE)}>Older →</Chip>}
            </span>
          }
        />
      )}
    </Load>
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

/** Views issued on one day (the engine's insights/<date>.json): ranking strategies sorted by score (magnitude) from high to low. */
function InsightDayPanel({ runId, days }: { runId: string; days: string[] }) {
  const [d, setD] = useState(days[days.length - 1]);
  const q = useApi<InsightDay>(`/backtests/${runId}/insights/${d}`);
  return (
    <div className="cx-stack">
      <Panel flush>
        <PanelHead title="Daily insights" note={`Insights on ${days.length} days`}>
          <select value={d} onChange={(e) => setD(e.target.value)} style={fieldStyle} aria-label="Insight day">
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

function LogPanel({ runId, download: canDownload }: { runId: string; download?: boolean }) {
  const [all, setAll] = useState(false);
  const q = useApi<Log>(`/backtests/${runId}/log?tail=${all ? 200000 : 500}`);
  const save = async () => {
    const full = await api<Log>(`/backtests/${runId}/log?tail=200000`);
    download(`log-${runId}.txt`, full.lines.join("\n"), "text/plain");
  };
  return (
    <Panel flush>
      <PanelHead
        title="Log"
        note={q.data && (q.data.lines.length < q.data.total ? `Last ${q.data.lines.length} of ${q.data.total} lines` : `${q.data.total} lines`)}
      >
        {q.data && q.data.lines.length < q.data.total && <Chip onClick={() => setAll(true)}>Show all</Chip>}
        {canDownload && <Button onClick={save}>Download</Button>}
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
