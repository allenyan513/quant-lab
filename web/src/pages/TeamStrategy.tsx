/** 一个登记的策略（ql new 登记，quantlab/engine/registry.py）：作者、说明、每一次回测的统计和净值曲线。
 *  回测在各人本机跑（ql backtest），跑完自动登记进库、传曲线，所以线上和本机的后台都看得到。
 *  勾几次回测，净值叠在一张图上比；引擎改过（成交规则、统计和服务器上的不一样）、有没提交的改动的，打上标记。 */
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

/** 表里列出来的统计（statistics.py 算的；名字和 run.json 里的一样）。 */
export const KPIS = ["Annual Return", "Excess Annual Return", "Sharpe Ratio", "Max Drawdown", "Annual Volatility", "Turnover (Annual)"] as const;

const stat = (b: TeamBacktest, k: string) => b.summary?.statistics?.[k] ?? "—";

export function runSpan(b: TeamBacktest): string {
  const p = b.params as { start?: string | null; end?: string | null };
  return `${p.start ? day(p.start) : "set in the algorithm"} → ${p.end ? day(p.end) : "last day"}`;
}

/** 一次回测在图例和表里的叫法：时间加参数。 */
const label = (b: TeamBacktest) => `${time(b.started_at)} ${params(((b.params as { params?: Record<string, unknown> }).params) ?? {})}`;

/** 引擎和代码的标记：引擎改过的不和别人的放在一起比；有没提交的改动的，代码版本带 -dirty。 */
function Flags({ b }: { b: TeamBacktest }) {
  return (
    <span className="cx-inline">
      <span className="num">{b.code_version.replace(/-dirty$/, "")}</span>
      {b.code_version.endsWith("-dirty") && <Pill tone="muted">Uncommitted changes</Pill>}
      {b.engine_standard === false && <Pill tone="warn">Engine modified</Pill>}
    </span>
  );
}

/** 勾的几次回测的净值叠在一张图上；基准（SPY）取第一次的。 */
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
    if (picked === null && q.data) setPicked(withCurve.slice(0, 1).map((b) => b.run_id));   // 默认勾最近一次有曲线的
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
