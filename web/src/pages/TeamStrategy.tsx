/** A registered strategy (registered with `ql new`, quantlab/engine/registry.py): author, description, statistics and equity curve of every backtest.
 * Backtests run on each person's machine (`ql backtest`) and are registered in the database with their curves automatically, so both the online and local consoles show them.
 * Tick several backtests to overlay their equity curves on one chart; backtests where the engine was modified (fill rules or statistics differ from the server's) or with uncommitted changes are flagged. */
import { useEffect, useMemo, useState } from "react";
import { useParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { TeamBacktest, TeamCurves, TeamStrategyDetail } from "../api/types";
import { Lines } from "../charts";
import { DataTable, Load, RunStatus } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { Chip, Empty, Facts, Panel, Pill } from "../design/ui";
import { day, time } from "../lib/format";
import { params } from "./Backtests";

/** Statistics listed in the table (computed by statistics.py; names match the ones in run.json). */
export const KPIS = ["Annual Return", "Excess Annual Return", "Sharpe Ratio", "Max Drawdown", "Annual Volatility", "Turnover (Annual)"] as const;

const stat = (b: TeamBacktest, k: string) => b.summary?.statistics?.[k] ?? "—";

export function runSpan(b: TeamBacktest): string {
  const p = b.params as { start?: string | null; end?: string | null };
  return `${p.start ? day(p.start) : "set in the algorithm"} → ${p.end ? day(p.end) : "last day"}`;
}

/** How a backtest is named in the legend and table: time plus parameters. */
const label = (b: TeamBacktest) => `${time(b.started_at)} ${params(((b.params as { params?: Record<string, unknown> }).params) ?? {})}`;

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
        <Empty>Select a backtest with a curve in the table below to plot its equity here.</Empty>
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

export default function TeamStrategy() {
  const { name = "" } = useParams();
  const q = useApi<TeamStrategyDetail>(`/team/strategies/${encodeURIComponent(name)}`);
  const [picked, setPicked] = useState<string[] | null>(null);
  const withCurve = q.data?.backtests.filter((b) => b.has_curve) ?? [];
  useEffect(() => {
    if (picked === null && q.data) setPicked(withCurve.slice(0, 1).map((b) => b.run_id));   // by default tick the latest backtest that has a curve
  }, [q.data]); // eslint-disable-line react-hooks/exhaustive-deps
  const toggle = (id: string) => setPicked((p) => ((p ?? []).includes(id) ? (p ?? []).filter((x) => x !== id) : [...(p ?? []), id]));
  const chosen = withCurve.filter((b) => (picked ?? []).includes(b.run_id));
  return (
    <Load q={q} what="strategy">
      {(d) => (
        <>
          <PageHead title={d.strategy.title} lede={d.strategy.description || "(No description yet)"} />
          <PageSection pad="bottom">
            <Facts
              rows={[
                { label: "Name", value: d.strategy.name },
                { label: "Author", value: d.strategy.owner, num: false },
                { label: "Registered", value: day(d.strategy.created_at) },
                { label: "Code", value: `strategies/${d.strategy.name}/` },
                { label: "Backtests", value: `${d.backtests.length}` },
              ]}
            />
          </PageSection>
          <PageSection pad="bottom">
            <Curves name={d.strategy.name} runs={chosen} />
          </PageSection>
          <PageSection pad="bottom">
            <DataTable
              rows={d.backtests}
              rowKey={(b) => b.run_id}
              scroll
              empty={`No backtests yet. Run one locally: uv run ql backtest ${d.strategy.name} --start 2015-01-01`}
              cols={[
                {
                  key: "pick",
                  title: "Plot",
                  width: 64,
                  sort: false,
                  render: (b) =>
                    b.has_curve ? (
                      <Chip pressed={(picked ?? []).includes(b.run_id)} onClick={() => toggle(b.run_id)}>
                        {(picked ?? []).includes(b.run_id) ? "Selected" : "Select"}
                      </Chip>
                    ) : (
                      <span className="ui-meta">—</span>
                    ),
                },
                { key: "started_at", title: "Time", width: 150, render: (b) => <span className="num">{time(b.started_at)}</span> },
                { key: "status", title: "Status", width: 84, render: (b) => <RunStatus status={b.status} /> },
                { key: "span", title: "Period", width: 200, render: (b) => <span className="num">{runSpan(b)}</span>, sort: false },
                {
                  key: "params",
                  title: "Params",
                  width: 140,
                  sort: false,
                  render: (b) => <span className="num">{params(((b.params as { params?: Record<string, unknown> }).params) ?? {})}</span>,
                },
                ...KPIS.map((k) => ({ key: k, title: k, num: true, width: 92, sort: false as const, render: (b: TeamBacktest) => <span className="num">{stat(b, k)}</span> })),
                { key: "code_version", title: "Code", width: 220, render: (b) => <Flags b={b} />, sort: false },
                { key: "error", title: "Error", wrap: true, sort: false, render: (b) => (b.error ? <span className="c-down">{b.error}</span> : "") },
              ]}
            />
          </PageSection>
        </>
      )}
    </Load>
  );
}
