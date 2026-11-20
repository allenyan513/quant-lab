/** 尺子的结论（PRD 7.2 节的规则逐条打勾或打叉）和评估的几张图。回测详情和研究详情共用。
 *  数字是 Terminal 的 KpiStrip，规则是 Facts，过线与否是 Pill。 */
import type { Evaluation, Summary } from "../api/types";
import { GradeLines, Lines, MonthlyMain, YearlyBars } from "../charts";
import { Empty, Facts, KpiCell, KpiStrip, Panel, PanelHead } from "../design/ui";
import { num, signed } from "../lib/format";
import { Pass } from "./console";

const CHECK_NAME: Record<string, string> = {
  "main>0,t>=2": "主指标 > 0 且 t ≥ 2",
  "两段都>0": "2008–2020 和 2021 以后两段都 > 0",
  "ex_s_t>-2": "护栏：S 档平均超额收益的 t > −2",
  "changed<25": "护栏：每月换档的比例 < 25%",
};

const tone = (v: number | null | undefined) => (v == null ? undefined : v > 0 ? "up" : v < 0 ? "down" : undefined);

export function Conclusion({ s, trials }: { s: Partial<Summary> | null | undefined; trials?: number | null }) {
  if (!s)
    return (
      <Panel flush>
        <Empty>没有评估结果（回测没跑完，或者没要求评估）。</Empty>
      </Panel>
    );
  return (
    <div className="cx-stack">
      <KpiStrip columns={5}>
        <KpiCell label="主指标（百分点）" value={signed(s.main)} sub={`Newey-West t = ${num(s.main_t)}`} tone={tone(s.main)} size="lg" />
        <KpiCell label="两段" value={`${signed(s.main_2008_2020)} / ${signed(s.main_2021)}`} sub="2008–2020 / 2021 以后" />
        <KpiCell label="S 减 D" value={signed(s.s_d)} sub={`t = ${num(s.s_d_t)}`} tone={tone(s.s_d)} />
        <KpiCell label="护栏" value={`${num(s.ex_s_t)} · ${num(s.changed, 1)}%`} sub="S 档超额的 t · 每月换档" />
        <KpiCell label="覆盖率" value={`${num(s.coverage, 1)}%`} sub={trials ? `同名试过 ${trials} 组参数` : undefined} />
      </KpiStrip>
      <Panel flush>
        <PanelHead title="过线了吗">
          <Pass ok={s.passed} />
        </PanelHead>
        <Facts
          rows={Object.entries(s.checks ?? {}).map(([k, ok]) => ({
            label: CHECK_NAME[k] ?? k,
            value: <span className={ok ? "c-up" : "c-down"}>{ok ? "✓ 通过" : "✗ 没过"}</span>,
            num: false,
          }))}
        />
        {trials && trials > 1 ? (
          <p className="ui-muted cx-foot">试得越多，偶然过线的机会越大：同一个名字已经试过 {trials} 组参数。</p>
        ) : null}
      </Panel>
    </div>
  );
}

export function EvaluationCharts({ ev }: { ev: Evaluation }) {
  return (
    <div className="cx-cols-2 grid-2">
      <MonthlyMain ev={ev} />
      <GradeLines ev={ev} />
      <YearlyBars ev={ev} />
      <Lines
        title="换档比例和覆盖"
        note="每个评级日：换档的比例 %；评上级的股票数"
        data={ev.monthly.map((m) => ({ x: m.date.slice(0, 7), changed: m.changed, n: m.n }))}
        lines={[
          { key: "changed", name: "换档 %" },
          { key: "n", name: "评上级的数量" },
        ]}
      />
    </div>
  );
}
