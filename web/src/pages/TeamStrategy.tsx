/** 一个登记的策略（ql new 登记，quantlab/engine/registry.py）：作者、说明、每一次回测的统计。
 *  回测在各人本机跑（ql backtest），跑完自动登记进库，所以线上和本机的后台都看得到。 */
import { useParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { TeamBacktest, TeamStrategyDetail } from "../api/types";
import { DataTable, Load, RunStatus } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { Facts } from "../design/ui";
import { day, time } from "../lib/format";
import { params } from "./Backtests";

/** 表里列出来的统计（statistics.py 算的；名字和 run.json 里的一样）。 */
export const KPIS = ["年化收益", "超额年化", "夏普", "最大回撤", "年化波动", "换手率（年化）"] as const;

const stat = (b: TeamBacktest, k: string) => b.summary?.statistics?.[k] ?? "—";

export function runSpan(b: TeamBacktest): string {
  const p = b.params as { start?: string | null; end?: string | null };
  return `${p.start ? day(p.start) : "算法里写的"} → ${p.end ? day(p.end) : "最后一天"}`;
}

export default function TeamStrategy() {
  const { name = "" } = useParams();
  const q = useApi<TeamStrategyDetail>(`/team/strategies/${encodeURIComponent(name)}`);
  return (
    <Load q={q} what="策略">
      {(d) => (
        <>
          <PageHead title={d.strategy.title} lede={d.strategy.description || "（还没写说明）"} />
          <PageSection pad="bottom">
            <Facts
              rows={[
                { label: "名字", value: d.strategy.name },
                { label: "作者", value: d.strategy.owner, num: false },
                { label: "登记", value: day(d.strategy.created_at) },
                { label: "代码", value: `strategies/${d.strategy.name}/` },
                { label: "回测", value: `${d.backtests.length} 次` },
              ]}
            />
          </PageSection>
          <PageSection pad="bottom">
            <DataTable
              rows={d.backtests}
              rowKey={(b) => b.run_id}
              scroll
              empty={`还没有回测。在本机跑：uv run ql backtest ${d.strategy.name} --start 2015-01-01`}
              cols={[
                { key: "started_at", title: "时间", width: 150, render: (b) => <span className="num">{time(b.started_at)}</span> },
                { key: "status", title: "状态", width: 84, render: (b) => <RunStatus status={b.status} /> },
                { key: "span", title: "回测区间", width: 200, render: (b) => <span className="num">{runSpan(b)}</span>, sort: false },
                {
                  key: "params",
                  title: "参数",
                  width: 140,
                  sort: false,
                  render: (b) => <span className="num">{params(((b.params as { params?: Record<string, unknown> }).params) ?? {})}</span>,
                },
                ...KPIS.map((k) => ({ key: k, title: k, num: true, width: 92, sort: false as const, render: (b: TeamBacktest) => <span className="num">{stat(b, k)}</span> })),
                { key: "code_version", title: "代码", width: 96, render: (b) => <span className="num">{b.code_version}</span> },
                { key: "error", title: "出错", wrap: true, sort: false, render: (b) => (b.error ? <span className="c-down">{b.error}</span> : "") },
              ]}
            />
          </PageSection>
        </>
      )}
    </Load>
  );
}
