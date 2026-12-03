/** A strategy's Paper trade tab (quantlab/paper.py, 2026-12-02), built to the approved canvas
 * (https://claude.ai/artifact/41jkovENmDPoJAmYEXeTdL): 1 Running, 2 Off, 3 Starting tonight, 4 Warnings (last night failed, drift, an
 * ended account). One account per strategy runs forward every trading night on simulated money; a code change on main starts a new
 * segment that keeps the account; switching paper off ends it. Reads GET /api/team/strategies/<name>/paper[?account=] and one day file
 * at a time (/paper/<account>/<day>). ?account= picks an account, ?view= overview | days | log, ?day= a day on the Days view. */
import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Paper, PaperAccount, PaperDay, PaperDayRow, PaperOrder, TeamStrategyDetail } from "../api/types";
import { Lines } from "../charts";
import { CodeView } from "../components/CodeView";
import { Button, DataTable, fieldStyle, Load } from "../components/console";
import { TabStrip } from "../design/public-chrome";
import { Chip, Empty, KpiCell, KpiStrip, Panel, PanelHead, Pill } from "../design/ui";
import { download, toCsv } from "../lib/csv";
import { codeLabel, dollars, duration, int, num, pct, time } from "../lib/format";

const VIEWS = ["overview", "days", "log"] as const;
type View = (typeof VIEWS)[number];

const weekday = (d: string) => new Date(`${d}T12:00:00Z`).toLocaleDateString("en-US", { weekday: "short", timeZone: "UTC" });
const signedPct = (v: number | null | undefined, digits = 2) => (v === null || v === undefined || Number.isNaN(v) ? "—" : `${v >= 0 ? "+" : "−"}${num(Math.abs(v) * 100, digits)}%`);
const toneOf = (s: string | null | undefined) => (!s || s === "—" ? undefined : s.startsWith("-") || s.startsWith("−") ? "down" : "up");
const side = (q: number) => (q >= 0 ? <Pill tone="up">Buy</Pill> : <Pill tone="down">Sell</Pill>);
const plural = (n: number, word: string) => `${n} ${word}${n === 1 ? "" : "s"}`;
const dayFile = (name: string, a: string, d: string) => `paper/${name}/${a}/${d}.json`;

/** Change of each day's equity against the row before it (the first row has none). */
function changes(days: PaperDayRow[]): Map<string, number | null> {
  return new Map(days.map((r, i) => [r.day, i ? r.equity / days[i - 1].equity - 1 : null]));
}

/** The day of the deepest drawdown, the high counted from the starting cash (as engine/statistics.py does). */
function worstDay(days: PaperDayRow[], cash: number | null): string | null {
  let peak = cash ?? 0;
  let worst = 0;
  let at: string | null = null;
  for (const r of days) {
    peak = Math.max(peak, r.equity);
    const dd = peak ? r.equity / peak - 1 : 0;
    if (dd < worst) [worst, at] = [dd, r.day];
  }
  return at;
}

export function PaperTrade({ d }: { d: TeamStrategyDetail }) {
  const name = d.strategy.name;
  const [sp] = useSearchParams();
  const want = sp.get("account");
  const q = useApi<Paper>(`/team/strategies/${encodeURIComponent(name)}/paper${want ? `?account=${encodeURIComponent(want)}` : ""}`, { refresh: 60 });
  return <Load q={q} what="paper account">{(p) => <PaperBody p={p} d={d} picked={want} />}</Load>;
}

function PaperBody({ p, d, picked }: { p: Paper; d: TeamStrategyDetail; picked: string | null }) {
  const running = p.accounts.find((a) => a.status === "running");
  const acct = p.accounts.find((a) => a.id === p.account);
  if (!acct || (!picked && !running)) return p.enabled ? <Starting p={p} d={d} /> : <Off p={p} d={d} />;
  return <AccountView p={p} acct={acct} name={d.strategy.name} />;
}

// -- 1 · Running (and C · an ended account, read only) --

function AccountView({ p, acct, name }: { p: Paper; acct: PaperAccount; name: string }) {
  const [sp, setSp] = useSearchParams();
  const view: View = VIEWS.includes(sp.get("view") as View) ? (sp.get("view") as View) : "overview";
  const ended = acct.status === "ended";
  const seg = acct.segments[acct.segments.length - 1];
  const last = p.nights[0];
  const failed = !ended && last?.status === "failed" && (!p.next_open || last.as_of > p.next_open);
  const href = (v: View) => {
    const next = new URLSearchParams(sp);
    if (v === "overview") next.delete("view");
    else next.set("view", v);
    next.delete("day");
    return `?${next}`;
  };
  const pickAccount = (id: string) => {
    const next = new URLSearchParams(sp);
    if (id === p.accounts.find((a) => a.status === "running")?.id) next.delete("account");
    else next.set("account", id);
    next.delete("day");
    setSp(next, { replace: true });
  };
  return (
    <div className="cx-stack">
      {failed && last && <FailedNight name={name} night={last} through={p.latest?.day ?? null} />}
      {p.latest?.drift && <Drift day={p.latest} />}
      <div className="cx-inline" style={{ justifyContent: "space-between", flexWrap: "wrap", gap: 12 }}>
        <span className="cx-inline" style={{ flexWrap: "wrap" }}>
          {ended ? <Pill tone="muted" size="md">Ended</Pill> : <Pill tone="up" size="md">Running</Pill>}
          <span className="ui-meta">
            Account <span className="num">{acct.id}</span>
            {ended ? (
              <>
                {" "}· <span className="num">{acct.start} → {acct.end ?? "—"}</span>
                {acct.reason && <> · ended: {acct.reason}</>}
              </>
            ) : (
              <>
                {" "}· since <span className="num">{acct.start}</span> with <span className="num">{dollars(acct.cash)}</span> · segment {seg?.n}
                {seg && <> on <span className="num">{codeLabel(seg.commit)}</span></>}
                {last && (
                  <>
                    {" "}· last night <span className="num">{last.as_of}</span> {last.status === "succeeded" ? "done" : last.status} in{" "}
                    <span className="num">{duration(last.started_at, last.finished_at)}</span>
                  </>
                )}
              </>
            )}
          </span>
        </span>
        {p.accounts.length > 1 && (
          <label className="cx-inline ui-meta">
            Account
            <select aria-label="Paper account" value={acct.id} onChange={(e) => pickAccount(e.target.value)} style={fieldStyle}>
              {[...p.accounts].reverse().map((a) => (
                <option key={a.id} value={a.id}>
                  {a.id} · {a.status === "running" ? `since ${a.start} · running` : `${a.start} → ${a.end ?? "—"} · ended`}
                </option>
              ))}
            </select>
          </label>
        )}
      </div>
      <Kpis p={p} acct={acct} />
      <TabStrip
        items={[
          { key: "overview", href: href("overview"), label: "Overview", on: view === "overview" },
          { key: "days", href: href("days"), label: "Days", count: p.days.length, on: view === "days" },
          { key: "log", href: href("log"), label: "Last night", on: view === "log" },
        ]}
      />
      {view === "overview" && <Overview p={p} acct={acct} name={name} />}
      {view === "days" && <Days p={p} acct={acct} name={name} />}
      {view === "log" && <LastNight p={p} acct={acct} name={name} />}
    </div>
  );
}

function Kpis({ p, acct }: { p: Paper; acct: PaperAccount }) {
  const s = p.statistics;
  const t = p.totals;
  const ended = acct.status === "ended";
  const rows = p.days.filter((r) => r.day >= acct.start);
  const change = rows.length ? changes(p.days).get(rows[rows.length - 1].day) : null;
  const worst = worstDay(rows, acct.cash);
  return (
    <KpiStrip columns={8}>
      <KpiCell size="sm" label={ended ? "End equity" : "Equity"} value={dollars(p.latest?.equity)} sub={`from ${dollars(acct.cash)}`} />
      <KpiCell size="sm" label={ended ? "Whole run" : "Since start"} value={s["Total Return"] ?? "—"} tone={toneOf(s["Total Return"])} sub={`SPY ${s["Benchmark Return"] ?? "—"}`} />
      {ended ? (
        <KpiCell size="sm" label="Last day" value={p.latest?.day ?? "—"} />
      ) : (
        <KpiCell size="sm" label="Today" value={signedPct(change)} tone={change == null ? undefined : change >= 0 ? "up" : "down"} sub={p.latest?.day} />
      )}
      <KpiCell size="sm" label="Sharpe" value={s["Sharpe Ratio"] ?? "—"} sub={p.short_history ? "short history" : undefined} />
      <KpiCell size="sm" label="Max drawdown" value={s["Max Drawdown"] ?? "—"} tone={s["Max Drawdown"] && s["Max Drawdown"] !== "0.00%" ? "down" : undefined} sub={worst ?? undefined} />
      <KpiCell size="sm" label="Trading days" value={int(t.trading_days ?? 0)} sub={`${acct.segments.length} segment${acct.segments.length === 1 ? "" : "s"}`} />
      <KpiCell size="sm" label="Orders" value={int(t.fills ?? 0)} sub="filled" />
      <KpiCell size="sm" label="Fees" value={dollars(t.fees ?? 0)} sub={`dividends ${dollars(t.dividends ?? 0)}`} />
    </KpiStrip>
  );
}

function Overview({ p, acct, name }: { p: Paper; acct: PaperAccount; name: string }) {
  return (
    <div className="cx-main-aside grid-main-aside">
      <div className="cx-stack">
        <EquityChart p={p} acct={acct} />
        <Positions p={p} name={name} />
      </div>
      <div className="cx-stack">
        {acct.status === "running" && <NextOpen p={p} />}
        <Segments p={p} acct={acct} />
        <AccountFacts p={p} acct={acct} />
      </div>
    </div>
  );
}

function EquityChart({ p, acct }: { p: Paper; acct: PaperAccount }) {
  const [range, setRange] = useState<"all" | "seg">("all");
  const seg = acct.segments[acct.segments.length - 1];
  const rows = useMemo(() => {
    const m = new Map<string, Record<string, unknown> & { x: string }>();
    for (const [k, pts] of Object.entries(p.charts.Equity ?? {})) for (const [x, v] of pts) m.set(x, { ...(m.get(x) ?? { x }), [k]: v });
    return [...m.values()].sort((a, b) => a.x.localeCompare(b.x));
  }, [p.charts]);
  const from = range === "seg" && seg?.from ? seg.from : "";
  const shown = rows.filter((r) => r.x >= from);
  const marks = acct.segments.slice(1).map((s) => ({ x: s.start, label: `Segment ${s.n}` }));
  return (
    <Lines
      title={
        <span className="cx-inline">
          Equity vs SPY
          <Chip pressed={range === "all"} onClick={() => setRange("all")}>Since start</Chip>
          {acct.segments.length > 1 && (
            <Chip pressed={range === "seg"} onClick={() => setRange("seg")}>
              Segment {seg.n}
            </Chip>
          )}
        </span>
      }
      note="Starts at 1; dashed = SPY (total return), same start; a dashed mark = a new segment"
      data={shown}
      size="lg"
      marks={marks.filter((m) => m.x >= from)}
      lines={[
        { key: "Strategy", name: "Account" },
        { key: "Benchmark", name: "SPY", dashed: true },
      ]}
    />
  );
}

function Positions({ p, name }: { p: Paper; name: string }) {
  const day = p.latest;
  const rows = day?.positions ?? [];
  const csv = () =>
    download(
      `${name}-${p.account}-positions-${day?.day}.csv`,
      toCsv(
        rows.map((r) => ({ ...r })),
        ["symbol", "sid", "quantity", "avg_price", "price", "value", "weight", "since"],
      ),
    );
  return (
    <DataTable
      rows={rows}
      rowKey={(r) => String(r.sid)}
      sort={{ key: "value", desc: true }}
      empty="No positions: the account holds only cash."
      head={
        <PanelHead
          title="Positions"
          note={
            day && (
              <>
                at the <span className="num">{day.day}</span> close · {rows.length} holding{rows.length === 1 ? "" : "s"} · cash <span className="num">{dollars(day.cash)}</span>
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
          sort: (r) => (r.price === null ? null : (r.price - r.avg_price) * r.quantity),
          render: (r) => {
            const v = r.price === null ? null : (r.price - r.avg_price) * r.quantity;
            return <span className={v === null ? undefined : v >= 0 ? "c-up" : "c-down"}>{v === null ? "—" : `${v >= 0 ? "+" : ""}${dollars(v)}`}</span>;
          },
        },
        { key: "since", title: "Held since", num: true, render: (r) => r.since },
      ]}
    />
  );
}

/** What the strategy decided last night: these fill at the next open. Values at the last close (a symbol not held has none). */
function NextOpen({ p }: { p: Paper }) {
  const orders = (p.latest?.orders_next ?? []).filter((o) => o.status === "open");
  const close = new Map((p.latest?.positions ?? []).map((x) => [x.sid, x.price]));
  const value = (o: PaperOrder) => {
    const px = close.get(o.sid);
    return px == null ? null : Math.abs(o.quantity) * px;
  };
  const tags = [...new Set(orders.map((o) => o.tag).filter(Boolean))];
  return (
    <DataTable
      rows={orders}
      rowKey={(o) => String(o.order_id)}
      empty="No orders for the next open."
      head={
        <>
          <PanelHead title="Next open" note={p.next_open && <span className="num">{weekday(p.next_open)} {p.next_open} 09:30</span>} />
          <p className="tu-note" style={{ padding: "12px 16px 0", margin: 0 }}>
            Decided last night by the strategy; they fill at the open with the same rules as a backtest (open price plus slippage, fees). Values here use the last close.
          </p>
        </>
      }
      foot={tags.length > 0 && <span className="ui-meta">tag <span className="num">{tags.join(", ")}</span></span>}
      cols={[
        { key: "symbol", title: "Symbol", render: (o) => <span className="num fw6">{o.symbol}</span> },
        { key: "side", title: "Side", sort: (o) => o.quantity >= 0, render: (o) => side(o.quantity) },
        { key: "quantity", title: "Shares", num: true, sort: (o) => Math.abs(o.quantity), render: (o) => int(Math.abs(o.quantity)) },
        { key: "value", title: "≈ Value", num: true, sort: value, render: (o) => dollars(value(o)) },
      ]}
    />
  );
}

function Segments({ p, acct }: { p: Paper; acct: PaperAccount }) {
  const eq = new Map(p.days.map((r) => [r.day, r.equity]));
  const first = p.days[0]?.day;
  return (
    <Panel flush>
      <PanelHead title="Segments" note="one per code version" />
      <ol className="cx-steps">
        {[...acct.segments].reverse().map((s) => {
          const mine = p.days.filter((r) => r.segment === s.n && r.day >= acct.start);
          const start = eq.get(s.from ?? first ?? "") ?? acct.cash;
          const end = mine.length ? mine[mine.length - 1].equity : null;
          const ret = start && end ? end / start - 1 : null;
          const now = s.end === null && acct.status === "running";
          return (
            <li key={s.n}>
              <span className="cx-step-mark" data-state={now ? "now" : "done"} aria-hidden="true" />
              <span className="cx-stack-sm">
                <b>
                  Segment {s.n} <span className="num ui-meta">{codeLabel(s.commit)}</span>
                </b>
                <span className="ui-meta">
                  {now ? (
                    <>
                      From <span className="num">{s.start}</span>, running.
                    </>
                  ) : (
                    <>
                      <span className="num">
                        {s.start} → {s.end ?? acct.end ?? "—"}
                      </span>
                      .{" "}
                    </>
                  )}
                  {s.from ? (
                    <>
                      {" "}Took over the account as it stood at the <span className="num">{s.from}</span> close.
                    </>
                  ) : (
                    " Opened the account."
                  )}
                  {!now && s.end && acct.segments.some((x) => x.n === s.n + 1) && " Ended because the strategy's code changed on main."}
                </span>
              </span>
              <span className={`num ${ret === null ? "ui-meta" : ret >= 0 ? "c-up" : "c-down"}`}>{signedPct(ret, 1)}</span>
            </li>
          );
        })}
      </ol>
    </Panel>
  );
}

function AccountFacts({ p, acct }: { p: Paper; acct: PaperAccount }) {
  const last = p.nights[0];
  const next = `a${p.accounts.length + 1}`;
  return (
    <Panel>
      <h2 className="ui-ph-t">Account</h2>
      <dl className="cx-kv" style={{ gridTemplateColumns: "110px minmax(0, 1fr)", gap: "8px 12px", marginTop: 12 }}>
        <dt>Account</dt>
        <dd className="num">{acct.id}</dd>
        <dt>Started</dt>
        <dd>
          <span className="num">{acct.start}</span>, <span className="num">{dollars(acct.cash)}</span> from <span className="num">set_cash</span>
        </dd>
        <dt>Fills</dt>
        <dd>Same rules as backtests</dd>
        {last && (
          <>
            <dt>Last night</dt>
            <dd>
              <span className="num">{time(last.started_at)} ET</span>: {last.status === "succeeded" ? "done" : last.status} in{" "}
              <span className="num">{duration(last.started_at, last.finished_at)}</span>
              {p.latest && (p.latest.drift ? ", the replay differs from a stored day" : ", matches the stored days")}
            </dd>
          </>
        )}
        <dt>Engine</dt>
        <dd className="num">{p.latest?.engine ?? "—"}</dd>
        <dt>Data</dt>
        <dd className="num">{p.latest?.data_version ?? "—"}</dd>
      </dl>
      {acct.status === "running" && (
        <p className="tu-note" style={{ margin: "12px 0 0" }}>
          To start over with fresh cash, set <span className="num">paper_trade.enabled</span> to <span className="num">false</span>, then back to{" "}
          <span className="num">true</span>: that opens account <span className="num">{next}</span>. Code changes keep the account.
        </p>
      )}
    </Panel>
  );
}

// -- Days --

function Days({ p, acct, name }: { p: Paper; acct: PaperAccount; name: string }) {
  const [sp, setSp] = useSearchParams();
  const chg = useMemo(() => changes(p.days), [p.days]);
  const starts = new Set(acct.segments.filter((s) => s.n > 1).map((s) => s.start));
  const picked = sp.get("day") ?? p.latest?.day ?? null;
  const q = useApi<PaperDay>(picked ? `/team/strategies/${encodeURIComponent(name)}/paper/${acct.id}/${picked}` : null);
  const pick = (d: string) => {
    const next = new URLSearchParams(sp);
    next.set("day", d);
    setSp(next, { replace: true });
  };
  return (
    <div className="cx-main-aside grid-main-aside" style={{ gridTemplateColumns: "minmax(0, 5fr) minmax(0, 7fr)" }}>
      <DataTable
        rows={[...p.days].reverse()}
        rowKey={(r) => r.day}
        onRowClick={(r) => pick(r.day)}
        selected={(r) => r.day === picked}
        scroll
        head={<PanelHead title="Days" note="newest first · each day is stored once and never changed" />}
        cols={[
          { key: "day", title: "Day", sort: false, render: (r) => <span className="num c-accent-ink">{r.day}</span> },
          { key: "equity", title: "Equity", num: true, sort: false, render: (r) => dollars(r.equity) },
          {
            key: "change",
            title: "Change",
            num: true,
            sort: false,
            render: (r) => {
              const v = chg.get(r.day);
              return <span className={v == null ? "ui-meta" : v >= 0 ? "c-up" : "c-down"}>{signedPct(v)}</span>;
            },
          },
          { key: "fills", title: "Fills", num: true, sort: false, render: (r) => int(r.fills) },
          {
            key: "mark",
            title: "",
            sort: false,
            render: (r) =>
              r.drift ? <Pill tone="warn">drift</Pill> : starts.has(r.day) ? <Pill tone="accent">segment {r.segment}</Pill> : r.day < acct.start ? <Pill tone="muted">start</Pill> : null,
          },
        ]}
      />
      {picked && <Load q={q} what="day">{(day) => <DayDetail day={day} name={name} acct={acct} change={chg.get(day.day) ?? null} />}</Load>}
    </div>
  );
}

function DayDetail({ day, name, acct, change }: { day: PaperDay; name: string; acct: PaperAccount; change: number | null }) {
  const begins = acct.segments.find((s) => s.n > 1 && s.start === day.day);
  return (
    <div className="cx-stack">
      <Panel>
        <div className="cx-inline" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
          <h2 className="ui-ph-t">
            <span className="num">{day.day}</span> <span className="ui-meta">{weekday(day.day)}</span>
          </h2>
          <span className="ui-meta">
            segment {day.segment} · file <span className="num">{dayFile(name, acct.id, day.day)}</span>
          </span>
        </div>
        {day.day < acct.start && (
          <p className="tu-note" style={{ margin: "10px 0 0" }}>
            <Pill tone="muted">Start</Pill> The night before the first trading day: the starting cash, and the first orders for the next open.
          </p>
        )}
        {begins && (
          <p className="tu-note" style={{ margin: "10px 0 0" }}>
            <Pill tone="accent">Segment {begins.n} begins</Pill> The code on main changed. The new code took over the positions and cash of the{" "}
            <span className="num">{begins.from}</span> close and traded from this open.
          </p>
        )}
        {day.drift && (
          <p className="tu-note" style={{ margin: "10px 0 0" }}>
            <Pill tone="warn">Drift</Pill> That night's replay gave <span className="num">{dollars(day.drift.replay_equity)}</span> for{" "}
            <span className="num">{day.drift.first_day}</span>, stored <span className="num">{dollars(day.drift.stored_equity)}</span>.
          </p>
        )}
        <dl className="cx-kv" style={{ gridTemplateColumns: "110px minmax(0, 1fr)", gap: "8px 12px", marginTop: 12 }}>
          <dt>Equity</dt>
          <dd className="num">
            {dollars(day.equity)} {change !== null && <span className={change >= 0 ? "c-up" : "c-down"}>({signedPct(change)})</span>}
          </dd>
          <dt>Cash</dt>
          <dd className="num">{dollars(day.cash)}</dd>
          <dt>Holdings</dt>
          <dd className="num">{dollars(day.holdings)}</dd>
          <dt>SPY</dt>
          <dd className="num">{num(day.benchmark)}</dd>
          {day.dividends !== 0 && (
            <>
              <dt>Dividends</dt>
              <dd className="num">{dollars(day.dividends)}</dd>
            </>
          )}
        </dl>
      </Panel>
      <DataTable
        rows={day.fills}
        rowKey={(f) => String(f.order_id)}
        empty="Nothing to fill this day."
        head={<PanelHead title="Filled at the open" note="orders from the night before" />}
        cols={[
          { key: "symbol", title: "Symbol", render: (f) => <span className="num fw6">{f.symbol}</span> },
          { key: "side", title: "Side", sort: (f) => f.quantity >= 0, render: (f) => side(f.quantity) },
          { key: "quantity", title: "Shares", num: true, render: (f) => int(Math.abs(f.quantity)) },
          { key: "price", title: "Fill price", num: true, render: (f) => num(f.price) },
          { key: "value", title: "Value", num: true, sort: (f) => Math.abs(f.quantity) * f.price, render: (f) => dollars(Math.abs(f.quantity) * f.price) },
          { key: "fee", title: "Fee", num: true, render: (f) => num(f.fee) },
          { key: "tag", title: "Tag", render: (f) => <span className="num ui-meta">{f.tag}</span> },
        ]}
      />
      <Panel flush>
        <PanelHead title="Log of the day" note="algorithm clock, from this open to the next" />
        <pre className="cx-pre num" style={{ fontSize: 12.5, background: "var(--panel-2)" }}>
          {day.log.length ? day.log.join("\n") : "(nothing logged)"}
        </pre>
      </Panel>
    </div>
  );
}

// -- Last night --

function LastNight({ p, acct, name }: { p: Paper; acct: PaperAccount; name: string }) {
  const last = p.nights[0];
  const day = p.latest;
  const seg = acct.segments[acct.segments.length - 1];
  const lines = day
    ? [
        `paper ${name}: account ${acct.id}, segment ${seg?.n} (${codeLabel(seg?.commit)}, since ${seg?.start})`,
        `replayed segment ${seg?.n} from ${seg?.start} to the open of ${p.next_open ?? "—"}${seg?.from ? `, from the account at the ${seg.from} close` : ""}`,
        day.drift
          ? `check: the replay of ${day.drift.first_day} gives ${dollars(day.drift.replay_equity)}, stored ${dollars(day.drift.stored_equity)} (drift)`
          : "check: the stored days of this segment match the replay",
        `wrote ${dayFile(name, acct.id, day.day)}: equity ${dollars(day.equity)}, ${plural(day.positions.length, "position")}, ${plural(day.orders_next.filter((o) => o.status === "open").length, "order")} for ${p.next_open ?? "the next open"}`,
        `code ${day.code} · engine ${day.engine} · data ${day.data_version ?? "—"} · generated ${time(day.generated_at)} ET${day.backfilled ? " (backfilled)" : ""}`,
      ]
    : [];
  return (
    <div className="cx-stack">
      <Panel flush>
        <PanelHead title="Last night" note={<>step <span className="num">paper</span> of the daily pipeline{last && <> · <span className="num">{last.as_of}</span></>}</>}>
          <Link to="/daily" className="ui-meta c-accent-ink">
            All nights in Daily runs →
          </Link>
        </PanelHead>
        {lines.length ? (
          <pre className="cx-pre num" style={{ fontSize: 12.5, background: "var(--panel-2)" }}>
            {lines.join("\n")}
          </pre>
        ) : (
          <Empty>Nothing stored yet.</Empty>
        )}
      </Panel>
      <DataTable
        rows={p.nights}
        rowKey={(r) => r.run_id}
        empty="No paper night recorded yet."
        head={<PanelHead title="Recent nights" note={<>job_runs, product <span className="num">paper:{name}</span></>} />}
        cols={[
          { key: "as_of", title: "For", width: 110, render: (r) => <Link to={`/daily/${r.run_id}`} className="num c-accent-ink">{r.as_of}</Link> },
          { key: "status", title: "Status", width: 110, render: (r) => <Pill tone={r.status === "succeeded" ? "up" : r.status === "failed" ? "down" : "muted"}>{r.status}</Pill> },
          { key: "started_at", title: "Started (ET)", width: 150, render: (r) => <span className="num">{time(r.started_at)}</span> },
          { key: "took", title: "Took", num: true, width: 90, sort: false, render: (r) => duration(r.started_at, r.finished_at) },
          { key: "error", title: "Error", wrap: true, render: (r) => <span className="num c-down">{r.error ?? ""}</span> },
        ]}
      />
    </div>
  );
}

// -- 4 · Warnings: A last night failed, B drift --

function FailedNight({ name, night, through }: { name: string; night: Paper["nights"][number]; through: string | null }) {
  return (
    <Panel className="cx-failure">
      <div className="cx-inline" style={{ justifyContent: "space-between", flexWrap: "wrap" }}>
        <h2 className="ui-ph-t c-down">Last night's run failed: the day before <span className="num">{night.as_of}</span> is not stored yet</h2>
        <Link to={`/daily/${night.run_id}`} className="ui-meta c-accent-ink">
          This night in Daily runs →
        </Link>
      </div>
      <p className="num c-down" style={{ margin: "8px 0" }}>
        {night.error ?? night.error_kind ?? "failed"}
      </p>
      <p className="tu-note" style={{ margin: 0 }}>
        Stored days are untouched; the page shows <span className="num">{name}</span> as of <span className="num">{through ?? "—"}</span>. The pipeline tries again every
        30 minutes. Fix the code on main and the next try picks it up (a code change starts a new segment from the last stored day).
      </p>
    </Panel>
  );
}

function Drift({ day }: { day: PaperDay }) {
  const d = day.drift!;
  const gap = d.replay_equity - d.stored_equity;
  return (
    <Panel>
      <div className="cx-inline" style={{ flexWrap: "wrap" }}>
        <Pill tone="warn" size="md">Drift</Pill>
        <b>
          Last night's replay differs from what was stored for <span className="num">{d.first_day}</span>
        </b>
      </div>
      <p className="tu-note" style={{ margin: "8px 0 0" }}>
        Stored equity <span className="num">{dollars(d.stored_equity)}</span>, replay <span className="num">{dollars(d.replay_equity)}</span> (
        <span className="num">{gap >= 0 ? "+" : ""}{dollars(gap)}</span>). Most likely the data under that day was corrected, or the engine changed.
        Stored days stay exactly as they were; from <span className="num">{day.day}</span> on, the account continues from the replay.
      </p>
    </Panel>
  );
}

// -- 2 · Off, 3 · Starting tonight --

function EarlierAccounts({ p }: { p: Paper }) {
  const [sp] = useSearchParams();
  const ended = p.accounts.filter((a) => a.status === "ended");
  if (!ended.length) return null;
  const to = (id: string) => {
    const next = new URLSearchParams(sp);
    next.set("account", id);
    return `?${next}`;
  };
  return (
    <DataTable
      rows={[...ended].reverse()}
      rowKey={(a) => a.id}
      head={<PanelHead title="Earlier accounts" note="kept, read only" />}
      cols={[
        { key: "id", title: "Account", width: 80, render: (a) => <Link to={to(a.id)} className="num fw6 c-accent-ink">{a.id}</Link> },
        { key: "span", title: "Days", sort: false, render: (a) => <span className="num ui-meta">{a.start} → {a.end ?? "—"}</span> },
      ]}
    />
  );
}

function Off({ p, d }: { p: Paper; d: TeamStrategyDetail }) {
  const name = d.strategy.name;
  const bad = p.enabled === null;
  return (
    <div className="cx-fill-row">
      <Panel>
        <div className="cx-stack">
          <div className="cx-stack-sm">
            <span>
              <Pill tone="muted">Off</Pill>
            </span>
            <h2 className="ui-ph-t">
              Paper trading is off for <span className="num">{name}</span>
            </h2>
            {bad && <p className="tu-note c-down">Its config.json is refused (see the Code tab), so nothing runs until it is fixed.</p>}
            <p className="tu-note">
              When it is on, the daily pipeline runs this strategy forward every trading night on simulated money: one account, starting with the cash from{" "}
              <span className="num">set_cash</span>, filled with the same rules, fees and slippage as a backtest. Each day is stored once and never changed. Nothing real is
              bought or sold.
            </p>
            <p className="tu-note">
              It runs the code on <span className="num">main</span>. When that code changes, the account keeps its cash and positions and a new segment starts the next night.
            </p>
          </div>
          <span className="ui-meta">How to turn it on</span>
          <ol className="cx-steps">
            <li>
              <span className="cx-step-mark" aria-hidden="true" />
              <span className="cx-stack-sm">
                <b>Try it on your laptop</b>
                <span className="ui-meta">The same nightly replay over a stretch you pick, nothing stored: it prints the equity, fills and the orders it would place tonight.</span>
                <span className="num" style={{ fontSize: 13 }}>
                  uv run ql paper try {name} --from &lt;YYYY-MM-DD&gt;
                </span>
              </span>
              <span />
            </li>
            <li>
              <span className="cx-step-mark" aria-hidden="true" />
              <span className="cx-stack-sm">
                <b>
                  Set <span className="num">"enabled": true</span> in config.json
                </b>
                <span className="ui-meta">
                  On a branch, in a pull request into <span className="num">dev</span>.
                </span>
              </span>
              <span />
            </li>
            <li>
              <span className="cx-step-mark" aria-hidden="true" />
              <span className="cx-stack-sm">
                <b>Allen merges it into main</b>
                <span className="ui-meta">The first night after that opens the account; this tab fills from then on.</span>
              </span>
              <span />
            </li>
          </ol>
          <span className="ui-meta">What this tab shows once it runs</span>
          <div className="cx-grid-3">
            {[
              ["Equity since start", "One point per day against SPY; a mark where the code changed"],
              ["Positions and next open", "What it holds now, and the orders that fill at the next open"],
              ["Days", "Each day's fills, cash, equity and log, as stored that night"],
            ].map(([t, s]) => (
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
          <CodeView file="config.json" code={`"paper_trade": {\n  "enabled": false\n}`} />
          <p className="tu-note" style={{ padding: "12px 16px" }}>
            That is the only field. Starting cash comes from <span className="num">set_cash</span> in the code; the start day is the first night it runs.
          </p>
        </Panel>
        <EarlierAccounts p={p} />
      </div>
    </div>
  );
}

function Starting({ p, d }: { p: Paper; d: TeamStrategyDetail }) {
  const name = d.strategy.name;
  const cash = d.code?.cash ?? null;
  const n = p.accounts.length + 1;
  const dash = <span className="c-muted">—</span>;
  return (
    <div className="cx-stack">
      <div className="cx-inline" style={{ flexWrap: "wrap" }}>
        <Pill tone="accent" size="md">Starting tonight</Pill>
        <span className="ui-meta">
          Switched on in <span className="num">{codeLabel(d.code?.version)}</span>. Nothing has run yet.
        </span>
      </div>
      <KpiStrip columns={8}>
        <KpiCell size="sm" label="Equity" value={dollars(cash)} sub={d.code?.cash_set ? "from set_cash" : "the default cash"} />
        <KpiCell size="sm" label="Since start" value={dash} sub="SPY —" />
        <KpiCell size="sm" label="Today" value={dash} />
        <KpiCell size="sm" label="Sharpe" value={dash} />
        <KpiCell size="sm" label="Max drawdown" value={dash} />
        <KpiCell size="sm" label="Trading days" value="0" />
        <KpiCell size="sm" label="Orders" value="0" />
        <KpiCell size="sm" label="Fees" value="$0" />
      </KpiStrip>
      <div className="cx-main-aside grid-main-aside">
        <Panel flush>
          <PanelHead title="What happens next" />
          <ol className="cx-steps">
            <li>
              <span className="cx-step-mark" data-state="done" aria-hidden="true" />
              <span className="cx-stack-sm">
                <b>Switched on</b>
                <span className="ui-meta">
                  <span className="num">"paper_trade": {"{"}"enabled": true{"}"}</span> reached main
                </span>
              </span>
              <span />
            </li>
            <li>
              <span className="cx-step-mark" data-state="now" aria-hidden="true" />
              <span className="cx-stack-sm">
                <b>First night</b>
                <span className="ui-meta">
                  After tonight's close, the daily pipeline opens account <span className="num">a{n}</span> with {dollars(cash)} and runs the strategy up to the next open: its
                  first orders are decided and stored. No fills yet.
                </span>
              </span>
              <span className="num ui-meta">tonight</span>
            </li>
            <li>
              <span className="cx-step-mark" aria-hidden="true" />
              <span className="cx-stack-sm">
                <b>First fills</b>
                <span className="ui-meta">The orders fill at the next open (09:30). That night they are stored with the day's close.</span>
              </span>
              <span />
            </li>
            <li>
              <span className="cx-step-mark" aria-hidden="true" />
              <span className="cx-stack-sm">
                <b>Every trading night after</b>
                <span className="ui-meta">One more day, stored once. Equity, positions and days show here.</span>
              </span>
              <span />
            </li>
          </ol>
        </Panel>
        <div className="cx-stack">
          <Panel>
            <h3 className="tu-note-t">Good to know</h3>
            <p className="tu-note">A strategy that trains a model inside retrains on every nightly replay, so its nights take longer.</p>
            <p className="tu-note">
              Want a preview first? <span className="num">uv run ql paper try {name} --from &lt;YYYY-MM-DD&gt;</span> on your laptop.
            </p>
          </Panel>
          <EarlierAccounts p={p} />
        </div>
      </div>
    </div>
  );
}
