/** What a backtest and a paper account show alike (2026-12-02): the same engine, the same statistics (engine/statistics.py), so the same
 * headline, charts, statistics table, orders and log. BacktestDetail reads them from GET /backtests/<id>/…, PaperTrade from
 * GET /team/strategies/<name>/paper/<account>/…: both answer in the same shapes, so these take data or a base address, never a run id.
 *    Headline           the 8 headline KPIs; a page may swap two cells for its own (paper: Today, Trading days)
 *    ResultsTabs        the tab strip, with the page's own things on its right
 *    PerformanceCharts  equity vs SPY (1y / 5y / All, plus a page's own range and marks; it grows to fill its column), drawdown
 *    YearlyReturns      returns by year, strategy vs SPY
 *    StatsTable         every statistic, as the engine wrote them
 *    OrdersPanel        the fills, newest first, filter by symbol, CSV  (base + "/orders")
 *    LogPanel           the log's last lines, show all, download        (base + "/log")
 *    PositionsTable     holdings at one close: a paper day, or a backtest's end (GET /backtests/<id>/positions), CSV
 * The layout (2026-12-02, Allen: compact, the page does not scroll) is console.css .cx-results: headline, tabs, then .cx-results-row with two
 * .cx-results-col columns that scroll inside; Orders and Log sit in .cx-fill-grow and scroll inside too. */
import { type ReactNode, useMemo, useState } from "react";
import { api } from "../api/client";
import { useApi } from "../api/hooks";
import type { Charts, Holdings, Log, Orders } from "../api/types";
import { LinePlot } from "../charts";
import { TabStrip } from "../design/public-chrome";
import { Chip, KpiCell, KpiStrip, Loading, Panel, PanelHead, Pill } from "../design/ui";
import { download, toCsv } from "../lib/csv";
import { dollars, int, num, pct } from "../lib/format";
import { Button, CodeLines, DataTable, ErrorBox, fieldStyle, Load } from "./console";

export type Stats = Record<string, string>;
type Row = Record<string, unknown> & { x: string };

export function save(name: string, text: string, type: string) {
  const url = URL.createObjectURL(new Blob([text], { type }));
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  URL.revokeObjectURL(url);
}

export const signOf = (v: string | undefined | null) => (!v || v === "—" ? undefined : v.startsWith("-") || v.startsWith("−") ? "down" : "up");

/** The headline statistics (engine/statistics.py). `annual` and `excess` replace those two cells (a paper account: Today, Trading days). */
export function Headline({ stats, annual, excess }: { stats: Stats; annual?: ReactNode; excess?: ReactNode }) {
  const s = (k: string) => stats[k] ?? "—";
  return (
    <KpiStrip columns={8}>
      <KpiCell size="sm" label="Equity" value={s("End Equity")} />
      <KpiCell size="sm" label="Net profit" value={s("Total Return")} tone={signOf(stats["Total Return"])} sub={stats["Benchmark Return"] && `SPY ${stats["Benchmark Return"]}`} />
      {annual ?? (
        <KpiCell size="sm" label="Annual return" value={s("Annual Return")} tone={signOf(stats["Annual Return"])} sub={stats["Benchmark Annual Return"] && `SPY ${stats["Benchmark Annual Return"]}`} />
      )}
      <KpiCell size="sm" label="Sharpe" value={s("Sharpe Ratio")} sub={`volatility ${s("Annual Volatility")}`} />
      <KpiCell size="sm" label="Max drawdown" value={s("Max Drawdown")} tone={stats["Max Drawdown"] && stats["Max Drawdown"] !== "0.00%" ? "down" : undefined} />
      {excess ?? <KpiCell size="sm" label="Excess annual" value={s("Excess Annual Return")} tone={signOf(stats["Excess Annual Return"])} sub="vs SPY" />}
      <KpiCell size="sm" label="Orders" value={s("Fills")} sub={`turnover ${s("Turnover (Annual)")}/yr`} />
      <KpiCell size="sm" label="Fees" value={s("Fees")} sub={`dividends ${s("Dividends")}`} />
    </KpiStrip>
  );
}

export function rowsOf(series: Record<string, [string, number | null][]>): Row[] {
  const rows = new Map<string, Row>();
  for (const [s, points] of Object.entries(series)) for (const [d, v] of points) rows.set(d, { ...(rows.get(d) ?? { x: d }), [s]: v });
  return [...rows.values()].sort((a, b) => a.x.localeCompare(b.x));
}

const yearsBefore = (d: string, n: number) => `${Number(d.slice(0, 4)) - n}${d.slice(4)}`;

/** The tab strip of a run's results, with the page's own things on its right (a paper account: its status and account picker). */
export function ResultsTabs({ items, right }: { items: Parameters<typeof TabStrip>[0]["items"]; right?: ReactNode }) {
  return (
    <div className="cx-results-tabs">
      <TabStrip items={items} />
      {right}
    </div>
  );
}

/** Equity vs SPY and drawdown from the engine's charts ({Equity: {Strategy, Benchmark}, Drawdown: {Strategy}}); the equity chart grows to
 * the height its column has left (.cx-results-col). 1y / 5y show only when the curve is longer than that. `range`: one more chip (a paper
 * segment); `marks`: dashed lines (segment starts). Returns by year are YearlyReturns, for the right column. */
export function PerformanceCharts({ charts, range, marks }: {
  charts: Charts["charts"];
  range?: { label: string; from: string };
  marks?: { x: string; label?: string }[];
}) {
  const [pick, setPick] = useState<string>("all");
  const equity = useMemo(() => rowsOf(charts.Equity ?? {}), [charts]);
  const drawdown = useMemo(() => rowsOf(charts.Drawdown ?? {}), [charts]);
  const first = equity.length ? equity[0].x : "";
  const last = equity.length ? equity[equity.length - 1].x : "";
  const chips = [
    ...(["1y", "5y"] as const).filter((k) => last && yearsBefore(last, k === "1y" ? 1 : 5) > first).map((k) => ({ key: k, label: k, from: yearsBefore(last, k === "1y" ? 1 : 5) })),
    ...(range ? [{ key: "range", label: range.label, from: range.from }] : []),
    { key: "all", label: "All", from: "" },
  ];
  const from = chips.find((c) => c.key === pick)?.from ?? "";
  const shown = equity.filter((r) => r.x >= from);
  return (
    <div className="cx-grow-chart">
      <Panel flush>
        <PanelHead
          title={
            <span className="cx-inline">
              Equity vs benchmark
              {chips.length > 1 &&
                chips.map((c) => (
                  <Chip key={c.key} pressed={pick === c.key} onClick={() => setPick(c.key)}>
                    {c.label}
                  </Chip>
                ))}
            </span>
          }
          note={`from 1; dashed = SPY${marks?.length ? "; a mark = a new segment" : ""}; below: drawdown`}
        />
        <LinePlot
          className="cx-chart-main"
          xAxis={false}
          data={shown}
          marks={marks?.filter((m) => m.x >= from)}
          lines={[
            { key: "Strategy", name: "Strategy" },
            { key: "Benchmark", name: "SPY", dashed: true },
          ]}
        />
        <LinePlot
          className="cx-chart-dd"
          data={drawdown.filter((r) => r.x >= from)}
          yFormat={(v) => `${(v * 100).toFixed(0)}%`}
          lines={[{ key: "Strategy", name: "Drawdown" }]}
          legend={false}
        />
      </Panel>
    </div>
  );
}

/** Returns by year, strategy and SPY, from the equity curve: the last value of each year over the last of the year before. */
export function YearlyReturns({ charts }: { charts: Charts["charts"] }) {
  const equity = useMemo(() => rowsOf(charts.Equity ?? {}), [charts]);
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

export function StatsTable({ stats, note }: { stats: Stats; note?: ReactNode }) {
  const rows = Object.entries(stats);
  if (!rows.length) return null;
  return (
    <Panel flush>
      <PanelHead title="Statistics" note={note} />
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

/** The fills, newest first, from `${base}/orders` (a backtest's trades.csv, or a paper account's day files). `file`: the CSV's name. */
export function OrdersPanel({ base, file, empty }: { base: string; file: string; empty: string }) {
  const PAGE = 100;
  const [offset, setOffset] = useState(0);
  const [symbol, setSymbol] = useState("");
  const sym = symbol.trim();
  const filter = sym ? `&symbol=${encodeURIComponent(sym)}` : "";
  const q = useApi<Orders>(`${base}/orders?limit=${PAGE}&offset=${offset}${filter}`);
  const csv = async () => {
    const all = await api<Orders>(`${base}/orders?limit=5000${filter}`);
    const lines = ["day,symbol,quantity,price,value,fee,tag", ...all.orders.map((o) => [o.day, o.symbol, o.quantity, o.price, (o.quantity ?? 0) * (o.price ?? 0), o.fee, o.tag].join(","))];
    save(`orders-${file}.csv`, lines.join("\n"), "text/csv");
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
          empty={sym ? `No orders for ${sym}.` : empty}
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

/** The log's last 500 lines from `${base}/log`, "Show all", and (download) the whole log as a file named log-<file>.txt. */
export function LogPanel({ base, file, download }: { base: string; file: string; download?: boolean }) {
  const [all, setAll] = useState(false);
  const q = useApi<Log>(`${base}/log?tail=${all ? 200000 : 500}`);
  const keep = async () => {
    const full = await api<Log>(`${base}/log?tail=200000`);
    save(`log-${file}.txt`, full.lines.join("\n"), "text/plain");
  };
  return (
    <Panel flush>
      <PanelHead
        title="Log"
        note={q.data && (q.data.lines.length < q.data.total ? `Last ${q.data.lines.length} of ${q.data.total} lines` : `${q.data.total} lines`)}
      >
        {q.data && q.data.lines.length < q.data.total && <Chip onClick={() => setAll(true)}>Show all</Chip>}
        {download && <Button onClick={keep}>Download</Button>}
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

/** Holdings at one close (a paper account's last day, or a backtest's end): shares, cost, close, value, weight, unrealized, held since.
 * file names the CSV download (<file>-positions-<day>.csv). */
export function PositionsTable({ h, file, empty }: { h: Holdings; file: string; empty: string }) {
  const rows = h.positions;
  const csv = () =>
    download(
      `${file}-positions-${h.day}.csv`,
      toCsv(
        rows.map((r) => ({ ...r })),
        ["symbol", "sid", "quantity", "avg_price", "price", "value", "weight", "since"],
      ),
    );
  const unrealized = (r: Holdings["positions"][number]) => (r.price === null ? null : (r.price - r.avg_price) * r.quantity);
  return (
    <DataTable
      rows={rows}
      rowKey={(r) => String(r.sid)}
      sort={{ key: "value", desc: true }}
      scroll
      empty={empty}
      head={
        <PanelHead
          title="Positions"
          note={
            h.day && (
              <>
                at the <span className="num">{h.day}</span> close · {rows.length} holding{rows.length === 1 ? "" : "s"}
                {h.cash !== null && (
                  <>
                    {" "}
                    · cash <span className="num">{dollars(h.cash)}</span>
                  </>
                )}
              </>
            )
          }
        >
          {rows.length > 0 && <Button onClick={csv}>Download CSV</Button>}
        </PanelHead>
      }
      cols={[
        { key: "symbol", title: "Symbol", width: 90, render: (r) => <span className="num fw6">{r.symbol}</span> },
        { key: "quantity", title: "Shares", num: true, render: (r) => int(r.quantity) },
        { key: "avg_price", title: "Avg cost", num: true, render: (r) => num(r.avg_price) },
        { key: "price", title: "Close", num: true, render: (r) => num(r.price) },
        { key: "value", title: "Value", num: true, render: (r) => dollars(r.value) },
        { key: "weight", title: "Weight", num: true, render: (r) => pct(r.weight) },
        {
          key: "unrealized",
          title: "Unrealized",
          num: true,
          sort: unrealized,
          render: (r) => {
            const v = unrealized(r);
            return <span className={v === null ? undefined : v >= 0 ? "c-up" : "c-down"}>{v === null ? "—" : `${v >= 0 ? "+" : ""}${dollars(v)}`}</span>;
          },
        },
        { key: "since", title: "Held since", num: true, render: (r) => r.since ?? "—" },
      ]}
    />
  );
}
