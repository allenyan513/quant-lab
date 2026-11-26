/** Overview: "how are we doing today". Four numbers on top, then an 8 + 4 workbench (today's distribution and grade changes for the current version | recent runs and alerts),
 * and the last 45 days grid at the bottom. Refreshes every 60 seconds. */
import { Fragment, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { BoardCell, GradeDay, Models, Overview as O, ProductInfo, Runs } from "../api/types";
import { BlockedCard } from "../components/BlockedCard";
import { GradeDist, Load, RunStatus } from "../components/console";
import { StrategyList } from "../components/StrategyList";
import { GradeBadge } from "../design/grade-badge";
import { PageHead, PageSection } from "../design/public-chrome";
import { Chip, cx, Empty, KpiCell, KpiStrip, Panel, PanelFoot, PanelHead, PanelLink, Pill, Row, Stack } from "../design/ui";
import { int, time } from "../lib/format";
import { GRADES, PRODUCT_NAME, productState, ROLE_NAME, runState } from "../lib/grades";
import { strategyPath, useProducts } from "../lib/product";

export default function Overview() {
  const q = useApi<O>("/overview", { refresh: 60 });
  return (
    <>
      <PageHead title="Overview" lede="Whether each strategy published today, how far the data goes, and the latest runs" />
      <PageSection pad="bottom">
        <Load q={q}>{(o) => <Today o={o} />}</Load>
      </PageSection>
    </>
  );
}

const pct = (n: number, total: number) => (total ? `${Math.round((100 * n) / total)}%` : "—");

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
  const p = o.products.find((x) => x.product === "grades");
  const lp = p?.last_published ?? null;
  const today = useApi<GradeDay>(lp ? `/grades/${lp.as_of}/${encodeURIComponent(lp.model_version)}` : null);
  const prevDay = today.data?.days.find((d) => d < (lp?.as_of ?? ""));
  const prev = useApi<GradeDay>(prevDay && lp ? `/grades/${prevDay}/${encodeURIComponent(lp.model_version)}` : null);
  const runs = useApi<Runs>("/runs?product=all&limit=8", { refresh: 60 }); // all strategies, plus data and factors
  const models = useApi<Models>("/models"); // versions of all strategies: the grid needs to know which one is current today
  const products = useProducts().data?.products ?? [];
  const d = o.data;
  const failed = d.checks.block_failed + d.checks.warn_failed;
  const counts = today.data?.head.counts ?? {};
  const size = today.data?.head.universe_size ?? null;
  const state = p ? productState(p.state) : null;
  const waiting = p?.state === "failed:data_not_ready" || p?.state === "not_started";
  return (
    <div className="cx-stack">
      <BlockedCard />
      <StrategyList products={products} overview={o} />
      <KpiStrip columns={4}>
        <KpiCell
          label="Data through"
          value={d.updated_through ?? "—"}
          tone={d.checks.block_failed > 0 ? "down" : undefined}
          sub={
            !d.checks.day ? (
              <span className="ui-muted">No check results yet</span>
            ) : failed === 0 ? (
              <span className="c-up">All checks passed ✓</span>
            ) : (
              <Link to="/data/checks" className="c-down">
                {d.checks.block_failed > 0 ? `${d.checks.block_failed} blocking check(s) failed` : `${d.checks.warn_failed} warning(s)`} →
              </Link>
            )
          }
        />
        <KpiCell
          label={`Long-term grades · ${o.as_of}`}
          value={p?.primary ? `${p.primary} ${state?.text ?? ""}` : "No current version"}
          tone={state?.tone === "up" ? "up" : state?.tone === "down" ? "down" : undefined}
          sub={p?.state === "published" && lp ? `No. ${lp.seq} · published ${time(p.published_at, false)}` : lp ? `Last: ${lp.as_of} No. ${lp.seq}` : "Never published"}
        />
        <KpiCell
          label="Universe"
          value={int(size)}
          sub={size !== null ? `Graded ${int(size - (counts.ungraded ?? 0))}` : "—"}
        />
        <KpiCell
          label="Next run"
          value={waiting ? "Waiting for FMP" : `${nextWeekday(o.as_of).slice(5)} (${weekday(nextWeekday(o.as_of))})`}
          tone={waiting ? undefined : "muted"}
          sub="After the US close, tries every 30 min and runs once the data is in"
        />
      </KpiStrip>

      <div className="cx-workbench grid-main-aside">
        <div className="cx-main cx-stack">
          <Panel flush>
            <PanelHead title={lp ? `${lp.model_version} · ${lp.as_of} distribution` : "Current version distribution"} note={size !== null ? `${int(size - (counts.ungraded ?? 0))} graded` : undefined}>
              {lp && <PanelLinkInline to={`${strategyPath("grades")}/grades/${lp.as_of}/${lp.model_version}`}>All grades</PanelLinkInline>}
            </PanelHead>
            {!lp ? (
              <Empty>No grades published yet.</Empty>
            ) : (
              <Load q={today} what="grades">
                {(g) => {
                  const graded = GRADES.reduce((s, x) => s + (g.head.counts?.[x] ?? 0), 0);
                  return (
                    <div className="cx-pad cx-stack-sm">
                      <GradeDist counts={g.head.counts ?? {}} />
                      <div className="cx-meta">
                        {GRADES.map((x) => (
                          <span key={x} className="cx-inline">
                            <GradeBadge grades={[x]} ticker={x} />
                            <b>{int(g.head.counts?.[x])}</b>
                            {pct(g.head.counts?.[x] ?? 0, graded)}
                          </span>
                        ))}
                      </div>
                    </div>
                  );
                }}
              </Load>
            )}
            {today.data && !prevDay && (
              <PanelFoot>
                <span className="ui-meta">Only one day published so far; no earlier grade day to compare with.</span>
              </PanelFoot>
            )}
          </Panel>
          {prevDay && <Changes today={today.data} prev={prev.data} prevDay={prevDay} />}
          <Board cells={o.board} asOf={o.as_of} roles={models.data} products={products} />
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
                        <Stack grow primary={<span className="num">{`${x.as_of} · ${x.model_version === "-" ? (PRODUCT_NAME[x.product] ?? x.product) : x.model_version}`}</span>} secondary={`${time(x.started_at)} · ${ROLE_NAME[x.role] ?? x.role}`} />
                        <RunStatus status={x.status} errorKind={x.error_kind} published={x.published_seq !== null} />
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

/** A text link on the right of PanelHead (PanelLink is the full row at the bottom of a panel; this one is a small link). */
function PanelLinkInline({ to, children }: { to: string; children: string }) {
  return (
    <Link to={to} className="c-accent-ink ui-meta">
      {children} →
    </Link>
  );
}

/** Compared with the previous grade date: number of upgrades and downgrades and the first few tickers. */
function Changes({ today, prev, prevDay }: { today?: GradeDay; prev?: GradeDay; prevDay?: string }) {
  const diff = useMemo(() => {
    if (!today || !prev) return null;
    const before = new Map(prev.rows.map((r) => [r.ticker, r.grade]));
    const up: { t: string; a: string; b: string }[] = [];
    const down: { t: string; a: string; b: string }[] = [];
    for (const r of today.rows) {
      const a = before.get(r.ticker);
      if (!a || !r.grade || a === r.grade) continue;
      (GRADES.indexOf(r.grade) < GRADES.indexOf(a) ? up : down).push({ t: r.ticker, a, b: r.grade });
    }
    return { up, down };
  }, [today, prev]);
  return (
    <Panel flush>
      <PanelHead title="Vs. previous grade day" note={prevDay ? `${prevDay} → ${today?.head.as_of}` : undefined} />
      {!today ? null : !diff ? (
        <Empty>Loading grades for {prevDay}…</Empty>
      ) : (
        <div className="cx-split">
          {(["up", "down"] as const).map((k) => (
            <div key={k} className="cx-pad cx-stack-sm">
              <span className="ui-meta">
                {k === "up" ? "Upgraded" : "Downgraded"} <b className={cx("num", k === "up" ? "c-up" : "c-down")}>{diff[k].length}</b>
              </span>
              <div className="cx-meta">
                {diff[k].slice(0, 10).map((x) => (
                  <Link key={x.t} to={`${strategyPath("grades")}/tickers/${x.t}`} className="cx-inline">
                    <b>{x.t}</b> {x.a}→{x.b}
                  </Link>
                ))}
                {diff[k].length > 10 && <span>…</span>}
              </div>
            </div>
          ))}
        </div>
      )}
    </Panel>
  );
}

function cellClass(c: BoardCell): string {
  if (c.published || c.status === "succeeded") return "cx-cell cx-cell-up";
  if (c.status === "running") return "cx-cell cx-cell-accent";
  if (c.status === "failed" || c.status === "conflict") return "cx-cell cx-cell-down";
  if (c.status === "closed") return "cx-cell cx-cell-closed";
  if (c.status === "duplicate") return "cx-cell cx-cell-muted";
  return "cx-cell";
}

function Legend() {
  const items: [string, string][] = [
    ["cx-cell-up", "Published / succeeded"],
    ["cx-cell-down", "Failed / conflict"],
    ["cx-cell-accent", "Running"],
    ["cx-cell-muted", "Duplicate"],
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

/** Last 45 days. Groups: at the top the two steps shared by all strategies (data, factors), then one group per strategy, ordered current version / past versions inside a group,
 * test rows are hidden by default; cells stretch with the width, one date label every 5 days. */
/** A row's name and order: today's current version reads "version current", other versions "version past", tests "test".
 * Look up by "strategy + version": looking up by version alone would treat another strategy's current version as a past one. */
function rowOf(c: BoardCell, roles: Map<string, string | null>): { label: string; rank: number; retired?: boolean } {
  if (c.product === "data") return { label: "Data", rank: 0 };
  if (c.product === "features") return { label: "Factors", rank: 1 };
  const v = c.model_version;
  if (v.endsWith("-test")) return { label: `${v} test`, rank: 5 };
  const role = roles.get(`${c.product}|${v}`);
  if (role === "primary") return { label: `${v} current`, rank: 2 };
  return { label: `${v} past`, rank: 4, retired: true };
}

function Board({ cells, asOf, roles, products }: { cells: BoardCell[]; asOf: string; roles?: Models; products: ProductInfo[] }) {
  const [tests, setTests] = useState(false);
  const shown = cells.filter((c) => tests || !c.model_version.endsWith("-test"));
  const days = window45(asOf, cells);
  const role = new Map((roles?.models ?? []).map((m) => [`${m.product}|${m.model_version}`, m.role]));
  const unique = (list: BoardCell[]) =>
    [...new Map(list.map((c) => [`${c.product}|${c.model_version}`, c])).values()].sort(
      (a, b) => rowOf(a, role).rank - rowOf(b, role).rank || a.model_version.localeCompare(b.model_version),
    );
  // the data and factor rows are always there (empty if there is no run)
  const base: BoardCell[] = (["data", "features"] as const).map((product) => ({ product, model_version: "-" }) as BoardCell);
  const known = new Set(["data", "features", ...products.map((p) => p.key)]);
  const groups = [
    { key: "shared", title: "Shared (all strategies)", rows: unique([...base, ...shown.filter((c) => c.product === "data" || c.product === "features")]) },
    ...products.map((p) => ({ key: p.key, title: `${p.title} · ${p.horizon}`, rows: unique(shown.filter((c) => c.product === p.key)) })),
    // a product missing from the registry (should not happen): draw it anyway so a row does not silently disappear
    { key: "other", title: "Other", rows: unique(shown.filter((c) => !known.has(c.product))) },
  ].filter((g) => g.rows.length > 0);
  const rows = groups.flatMap((g) => g.rows);
  const at = new Map(cells.map((c) => [`${c.product}|${c.model_version}|${c.as_of}`, c]));
  const hasTests = cells.some((c) => c.model_version.endsWith("-test"));
  return (
    <Panel flush>
      <PanelHead title="Last 45 days" note="One cell per row per day, grouped by strategy. Click a cell for that day's grades or run.">
        <Legend />
        {hasTests && (
          <Chip pressed={tests} onClick={() => setTests((v) => !v)}>
            Show tests
          </Chip>
        )}
      </PanelHead>
      {!rows.length ? (
        <Empty>No runs in the last 45 days.</Empty>
      ) : (
        <div className="cx-grid" style={{ gridTemplateColumns: `max-content repeat(${days.length}, minmax(8px, 1fr))` }}>
          {groups.map((g) => (
            <Fragment key={g.key}>
              <span className="cx-grouprow">{g.title}</span>
              {g.rows.map((r) => (
                <BoardRow key={`${r.product}|${r.model_version}`} r={r} days={days} at={at} row={rowOf(r, role)} />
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
      )}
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

function BoardRow({ r, days, at, row }: { r: BoardCell; days: string[]; at: Map<string, BoardCell>; row: { label: string; retired?: boolean } }) {
  const label = row.label;
  return (
    <>
      <span className={cx("cx-rowlabel", row.retired && "cx-retired")}>{label}</span>
      {days.map((d) => {
        const c = at.get(`${r.product}|${r.model_version}|${d}`);
        if (!c) return <span key={d} className="cx-cell" title={`${d} no run`} />;
        const s = runState(c.status, c.error_kind, c.published);
        const to =
          c.published && c.product !== "data" && c.product !== "features"
            ? `${strategyPath(c.product)}/grades/${c.as_of}/${c.model_version}`
            : `/daily${qs({ product: c.product, model: c.model_version === "-" ? undefined : c.model_version, from: c.as_of, to: c.as_of })}`;
        return <Link key={d} to={to} className={cellClass(c)} title={`${c.as_of} ${label}: ${s.text} (attempt ${c.attempt})`} />;
      })}
    </>
  );
}
