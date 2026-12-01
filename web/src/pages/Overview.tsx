/** Overview (2026-12-01, canvas https://claude.ai/artifact/H1cfLnUXJ6RBx8cjeUr2gV, Option A): what needs you, how every strategy
 * stands, how fresh the data is. One request (GET /api/overview), shared with the top bar's status dot, refreshed every 60 seconds.
 * The 45-day board and the latest runs moved to Daily runs; the blocked-data card stays on the Data page (a blocked update is a
 * Needs-you row here). */
import { Link } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { NeedsYou, Overview as O, OverviewStrategy } from "../api/types";
import { DataTable, Load } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { Empty, KpiCell, KpiStrip, Panel, PanelHead, Pill } from "../design/ui";
import { day, int, time } from "../lib/format";

export default function Overview() {
  const q = useApi<O>("/overview", { refresh: 60 });
  return (
    <>
      <PageHead title="Overview" lede="What needs you, how every strategy stands, and how fresh the data is" />
      <PageSection pad="bottom">
        <Load q={q}>
          {(o) => (
            <div className="cx-stack">
              <Needs items={o.needs_you} />
              <Strategies rows={o.strategies} />
              <DataTiles d={o.data} />
            </div>
          )}
        </Load>
      </PageSection>
    </>
  );
}

const LEVEL_TONE: Record<NeedsYou["level"], "down" | "warn" | "muted"> = { block: "down", warn: "warn", info: "muted" };

function Needs({ items }: { items: NeedsYou[] }) {
  return (
    <Panel flush>
      <PanelHead title="Needs you" note={items.length ? `${items.length}` : undefined} />
      {!items.length ? (
        <Empty>Nothing to do.</Empty>
      ) : (
        items.map((x, i) => (
          <Link key={i} to={x.link} className={x.level === "block" ? "cx-need cx-need-block" : "cx-need"}>
            <span className="cx-need-l">
              <Pill tone={LEVEL_TONE[x.level]}>{x.label}</Pill>
            </span>
            <span className="cx-need-t">{x.text}</span>
            <span className="c-accent-ink">→</span>
          </Link>
        ))
      )}
    </Panel>
  );
}

const OUT: Record<OverviewStrategy["outputs"]["state"], { tone: "up" | "down" | "accent" | "warn" | "muted"; text: string }> = {
  written: { tone: "up", text: "Written" },
  failed: { tone: "down", text: "Failed" },
  running: { tone: "accent", text: "Running" },
  waiting: { tone: "warn", text: "Waiting" },
  off: { tone: "muted", text: "Off" },
};
const signed = (v: string | null) => (!v ? undefined : v.startsWith("-") || v.startsWith("−") ? "c-down" : "c-up");

function Strategies({ rows }: { rows: OverviewStrategy[] }) {
  const on = rows.filter((r) => r.outputs.enabled).length;
  return (
    <DataTable
      rows={rows}
      rowKey={(r) => r.name}
      head={<PanelHead title="Strategies" note={`${rows.length} · ${on} with daily outputs`} />}
      empty="No strategies yet: make one with uv run ql new <name>."
      cols={[
        { key: "name", title: "Strategy", render: (r) => <Link to={`/strategy/${encodeURIComponent(r.name)}`} className="num fw6">{r.name}</Link> },
        {
          key: "outputs",
          title: "Daily outputs",
          sort: (r) => r.outputs.state,
          render: (r) => (
            <span className="cx-inline">
              <Pill tone={OUT[r.outputs.state].tone}>{OUT[r.outputs.state].text}</Pill>
              {r.outputs.at && <span className="num ui-meta">{time(r.outputs.at, false)}</span>}
            </span>
          ),
        },
        {
          key: "latest",
          title: "Latest backtest",
          sort: (r) => r.latest_backtest?.started_at ?? "",
          render: (r) =>
            r.latest_backtest ? (
              <Link to={`/strategy/${encodeURIComponent(r.name)}/backtests/${r.latest_backtest.run_id}`} className="num">
                {day(r.latest_backtest.started_at)} · {r.latest_backtest.by ?? "—"}
                {r.latest_backtest.status !== "completed" && ` · ${r.latest_backtest.status}`}
              </Link>
            ) : (
              <span className="ui-meta">none yet</span>
            ),
        },
        { key: "net", title: "Net profit", num: true, sort: false, render: (r) => <span className={signed(r.latest_backtest?.net ?? null)}>{r.latest_backtest?.net ?? "—"}</span> },
        { key: "sharpe", title: "Sharpe", num: true, sort: false, render: (r) => r.latest_backtest?.sharpe ?? "—" },
        { key: "backtests", title: "Backtests", num: true, render: (r) => int(r.backtests) },
        {
          key: "problems",
          title: "Problems",
          sort: false,
          wrap: true,
          render: (r) => (r.config_error ? <Pill tone="warn">config.json refused</Pill> : <span className="ui-meta">—</span>),
        },
      ]}
    />
  );
}

function DataTiles({ d }: { d: O["data"] }) {
  const c = d.checks;
  const cov = d.coverage;
  return (
    <Panel flush>
      <PanelHead title="Data">
        <Link to="/data" className="c-accent-ink">
          Data →
        </Link>
      </PanelHead>
      <KpiStrip columns={4}>
        <KpiCell
          label="Data through"
          value={d.updated_through ?? "—"}
          tone={d.behind ? "down" : undefined}
          sub={d.behind == null ? "No data yet" : d.behind === 0 ? "Up to date" : `${d.behind} trading day(s) behind`}
        />
        <KpiCell
          label={`Checks${c.day ? ` · ${c.day.slice(5)}` : ""}`}
          value={c.total ? `${c.passed} / ${c.total}` : "—"}
          tone={c.blocked ? "down" : undefined}
          sub={!c.total ? "No check results yet" : `${c.warned} warning(s), ${c.blocked} blocking`}
        />
        <KpiCell
          label={`Stocks priced${cov ? ` · ${cov.day.slice(5)}` : ""}`}
          value={cov ? int(cov.priced) : "—"}
          sub={cov && cov.previous ? `${((cov.priced / cov.previous) * 100).toFixed(1)}% of the day before` : "From the prices.coverage check"}
        />
        <KpiCell label="Open data issues" value={int(d.issues.open)} sub={`${int(d.quarantined)} stock(s) quarantined`} />
      </KpiStrip>
    </Panel>
  );
}
