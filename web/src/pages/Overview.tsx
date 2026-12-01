/** Overview: "how are we doing today". The strategy list (each live strategy: is today's result file written), three numbers,
 * then an 8 + 4 workbench (the last 45 days board | recent runs and alerts). Refreshes every 60 seconds. */
import { Fragment } from "react";
import { Link } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { BoardCell, Overview as O, ResultStatus, Runs, TeamStrategies } from "../api/types";
import { BlockedCard } from "../components/BlockedCard";
import { Load, RunStatus } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { Empty, KpiCell, KpiStrip, Panel, PanelHead, PanelLink, Pill, Row, Stack } from "../design/ui";
import { int, time } from "../lib/format";
import { resultState, stepName } from "../lib/status";

export default function Overview() {
  const q = useApi<O>("/overview", { refresh: 60 });
  return (
    <>
      <PageHead title="Overview" lede="Whether each live strategy wrote today's result, how far the data goes, and the latest runs" />
      <PageSection pad="bottom">
        <Load q={q}>{(o) => <Today o={o} />}</Load>
      </PageSection>
    </>
  );
}

/** The working day after a given day (holidays ignored: it is only a "next one" shown to people). */
function nextWeekday(day: string): string {
  const d = new Date(`${day}T12:00:00Z`);
  do d.setUTCDate(d.getUTCDate() + 1);
  while (d.getUTCDay() === 0 || d.getUTCDay() === 6);
  return d.toISOString().slice(0, 10);
}
const WEEK = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"];
const weekday = (day: string) => WEEK[new Date(`${day}T12:00:00Z`).getUTCDay()];

function Today({ o }: { o: O }) {
  const runs = useApi<Runs>("/runs?limit=8", { refresh: 60 });
  const team = useApi<TeamStrategies>("/team/strategies", { refresh: 300 });
  const d = o.data;
  const failed = d.checks.block_failed + d.checks.warn_failed;
  const written = o.results.filter((r) => r.written).length;
  const waiting = written < o.results.length;
  return (
    <div className="cx-stack">
      <BlockedCard />
      <StrategyList team={team.data?.strategies} results={o.results} />
      <KpiStrip columns={3}>
        <KpiCell
          label="Data through"
          value={d.updated_through ?? "—"}
          tone={d.checks.block_failed > 0 ? "down" : undefined}
          sub={
            <>
              {!d.checks.day ? (
                <span className="ui-muted">No check results yet</span>
              ) : failed === 0 ? (
                <span className="c-up">All checks passed ✓</span>
              ) : (
                <Link to="/data/checks" className="c-down">
                  {d.checks.block_failed > 0 ? `${d.checks.block_failed} blocking check(s) failed` : `${d.checks.warn_failed} warning(s)`} →
                </Link>
              )}
              {d.quarantined > 0 && (
                <>
                  <br />
                  <Link to="/data/review?kind=split&view=queue" className="c-warn">
                    {d.quarantined} stock(s) quarantined →
                  </Link>
                </>
              )}
            </>
          }
        />
        <KpiCell
          label={`Results · ${o.as_of}`}
          value={o.results.length ? `${written} of ${o.results.length} written` : "No live strategy"}
          tone={!o.results.length ? undefined : waiting ? undefined : "up"}
          sub="One file per live strategy per day: results/<id>/<date>.json"
        />
        <KpiCell
          label="Next run"
          value={waiting ? "Waiting for today" : `${nextWeekday(o.as_of).slice(5)} (${weekday(nextWeekday(o.as_of))})`}
          tone={waiting ? undefined : "muted"}
          sub="After the US close, tries every 30 min and runs once the data is in"
        />
      </KpiStrip>

      <div className="cx-workbench grid-main-aside">
        <div className="cx-main cx-stack">
          <Board cells={o.board} asOf={o.as_of} results={o.results} />
        </div>
        <div className="cx-aside cx-stack">
          <Panel flush>
            <PanelHead title="Latest runs" />
            <Load q={runs} what="runs">
              {(r) =>
                !r.runs.length ? (
                  <Empty>No runs yet.</Empty>
                ) : (
                  <>
                    {r.runs.map((x) => (
                      <Row key={x.run_id} href={`/daily/${x.run_id}`}>
                        <Stack grow primary={<span className="num">{`${x.as_of} · ${stepName(x.product)}`}</span>} secondary={time(x.started_at)} />
                        <RunStatus status={x.status} errorKind={x.error_kind} />
                      </Row>
                    ))}
                  </>
                )
              }
            </Load>
            <PanelLink href="/daily">All runs</PanelLink>
          </Panel>
          <Panel flush>
            <PanelHead title="Needs attention" note={o.alerts.length ? `${o.alerts.length}` : undefined} />
            {!o.alerts.length ? (
              <Empty>Nothing to handle.</Empty>
            ) : (
              o.alerts.map((a, i) => (
                <Row key={i} href={a.link ?? undefined} height={56}>
                  <Pill tone={a.level === "block" ? "down" : "warn"}>{a.level === "block" ? "Action" : "Warning"}</Pill>
                  <Stack grow primary={a.text} />
                </Row>
              ))
            )}
          </Panel>
        </div>
      </div>
    </div>
  );
}

/** One row per strategy (GET /api/team/strategies). A live strategy shows whether today's result is written (GET /api/overview results),
 * its version and how many insights / how many up; a strategy that only backtests shows its backtest count. Clicking goes to the strategy page. */
function StrategyList({ team, results }: { team?: TeamStrategies["strategies"]; results: ResultStatus[] }) {
  const today = new Map(results.map((r) => [r.strategy, r]));
  // a live strategy the list doesn't know yet (list still loading or out of date): still draw it from the overview
  const rows = [
    ...(team ?? []).map((t) => ({ name: t.name, title: t.title || t.name, live: t.live, version: t.version, backtests: t.backtests, latest: t.latest })),
    ...results.filter((r) => !(team ?? []).some((t) => t.name === r.strategy)).map((r) => ({ name: r.strategy, title: r.title, live: true, version: r.version, backtests: null, latest: null })),
  ];
  return (
    <Panel flush>
      <PanelHead title="Strategies" note={`${rows.length} · ${results.length} live`} />
      {!rows.length ? (
        <Empty>No strategies yet: make one with ql new (a folder in strategies/).</Empty>
      ) : (
        rows.map((s) => {
          const r = today.get(s.name);
          return (
            <Row key={s.name} href={`/strategy/${s.name}`} height={64}>
              <Stack grow primary={<b>{s.title}</b>} secondary={<span className="num">{s.name}</span>} />
              {r ? (
                <Stack
                  align="right"
                  primary={<span className="num">{r.written ? `${int(r.insights)} insights · ${int(r.up)} up` : `${r.as_of} not written yet`}</span>}
                  secondary={<span className="num">{`${r.version ?? "—"}${r.generated_at ? ` · ${time(r.generated_at, false)}` : ""}`}</span>}
                />
              ) : (
                <Stack align="right" primary={<span className="num">{s.backtests === null ? "—" : `${int(s.backtests)} backtests`}</span>} secondary={s.latest ? <span className="num">Latest {time(s.latest, false)}</span> : "No backtest yet"} />
              )}
              {r ? <Pill tone={r.written ? "up" : "warn"}>{r.written ? "Written" : "Not written"}</Pill> : null}
              <Pill tone={s.live ? "accent" : "muted"}>{s.live ? "Live" : "Backtest only"}</Pill>
            </Row>
          );
        })
      )}
    </Panel>
  );
}

function cellClass(state: string): string {
  if (state === "written" || state === "succeeded") return "cx-cell cx-cell-up";
  if (state === "running" || state === "queued") return "cx-cell cx-cell-accent";
  if (state.startsWith("failed")) return "cx-cell cx-cell-down";
  if (state === "missing") return "cx-cell cx-cell-warn";
  return "cx-cell";
}

function Legend() {
  const items: [string, string][] = [
    ["cx-cell-up", "Written / succeeded"],
    ["cx-cell-down", "Failed"],
    ["cx-cell-warn", "Missing"],
    ["cx-cell-accent", "Running"],
    ["", "No run"],
  ];
  return (
    <span className="cx-inline cx-legend-row ui-meta">
      {items.map(([c, t]) => (
        <span key={t}>
          <i className={`cx-cell cx-legend ${c}`} />
          {t}
        </span>
      ))}
    </span>
  );
}

const SHARED = ["data", "features"];

/** Last 45 days. Rows: the two steps shared by all strategies (data, features), then one row per live strategy (its result file that day).
 * Cells stretch with the width, one date label every 5 days. */
function Board({ cells, asOf, results }: { cells: BoardCell[]; asOf: string; results: ResultStatus[] }) {
  const days = window45(asOf, cells);
  const title = new Map(results.map((r) => [r.strategy, r.title]));
  const live = results.map((r) => r.strategy);
  // a row that has cells but is no longer live (or a step the frontend doesn't know): draw it anyway so a row does not silently disappear
  const other = [...new Set(cells.map((c) => c.product))].filter((r) => !SHARED.includes(r) && !live.includes(r)).sort();
  const groups = [
    { key: "shared", title: "Shared (all strategies)", rows: SHARED },
    { key: "live", title: "Live strategies (result file)", rows: live },
    { key: "other", title: "Other", rows: other },
  ].filter((g) => g.rows.length > 0);
  const at = new Map(cells.map((c) => [`${c.product}|${c.as_of}`, c]));
  const label = (row: string) => (SHARED.includes(row) ? stepName(row) : (title.get(row) ?? row));
  return (
    <Panel flush>
      <PanelHead title="Last 45 days" note="One cell per row per day. Click a strategy cell for that day's result, a shared cell for its run.">
        <Legend />
      </PanelHead>
      <div className="cx-grid" style={{ gridTemplateColumns: `max-content repeat(${days.length}, minmax(8px, 1fr))` }}>
        {groups.map((g) => (
          <Fragment key={g.key}>
            <span className="cx-grouprow">{g.title}</span>
            {g.rows.map((r) => (
              <BoardRow key={r} row={r} label={label(r)} days={days} at={at} />
            ))}
          </Fragment>
        ))}
        <span />
        {days.map((d, i) => (
          <span key={d} className="cx-daylabel">
            {i % 5 === 0 || i === days.length - 1 ? d.slice(5) : ""}
          </span>
        ))}
      </div>
    </Panel>
  );
}

/** The grid columns: every working day in the 45 days (days with no run still take a column, left empty), plus days in the data that fall on a weekend. */
function window45(asOf: string, cells: BoardCell[]): string[] {
  const out = new Set(cells.map((c) => c.as_of));
  const d = new Date(`${asOf}T12:00:00Z`);
  for (let i = 0; i < 45; i++) {
    if (d.getUTCDay() !== 0 && d.getUTCDay() !== 6) out.add(d.toISOString().slice(0, 10));
    d.setUTCDate(d.getUTCDate() - 1);
  }
  return [...out].sort();
}

function BoardRow({ row, label, days, at }: { row: string; label: string; days: string[]; at: Map<string, BoardCell> }) {
  const shared = SHARED.includes(row);
  return (
    <>
      <span className="cx-rowlabel">{label}</span>
      {days.map((d) => {
        const c = at.get(`${row}|${d}`);
        if (!c) return <span key={d} className="cx-cell" title={`${d} no run`} />;
        const s = resultState(c.state);
        // a written strategy day opens that day's result; anything else opens that day's runs
        const to = !shared && c.state === "written" ? `/strategy/${encodeURIComponent(row)}${qs({ day: c.as_of })}` : `/daily${qs({ from: c.as_of, to: c.as_of })}`;
        return <Link key={d} to={to} className={cellClass(c.state)} title={`${c.as_of} ${label}: ${s.text}${c.attempt && c.attempt > 1 ? ` (attempt ${c.attempt})` : ""}`} />;
      })}
    </>
  );
}
