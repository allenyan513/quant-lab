/** 尺子的结论卡片（PRD 7.2 节的规则逐条打勾或打叉）和评估的几张图。回测详情和研究详情共用。 */
import type { Evaluation, Summary } from "../api/types";
import { GradeLines, Lines, MonthlyMain, YearlyBars } from "../charts";
import { num, signed } from "../lib/format";
import { Pass, Tile } from "./ui";

const CHECK_NAME: Record<string, string> = {
  "main>0,t>=2": "主指标 > 0 且 t ≥ 2",
  "两段都>0": "2008–2020 和 2021 以后两段都 > 0",
  "ex_s_t>-2": "护栏：S 档平均超额收益的 t > −2",
  "changed<25": "护栏：每月换档的比例 < 25%",
};

export function Conclusion({ s, trials }: { s: Partial<Summary> | null | undefined; trials?: number | null }) {
  if (!s) return <div className="panel empty">没有评估结果（回测没跑完，或者没要求评估）。</div>;
  return (
    <div className="stack">
      <div className="row">
        <Tile label="主指标（百分点）" value={<span className="num">{signed(s.main)}</span>} note={`Newey-West t = ${num(s.main_t)}`} />
        <Tile label="两段" value={<span className="num">{signed(s.main_2008_2020)} / {signed(s.main_2021)}</span>} note="2008–2020 / 2021 以后" />
        <Tile label="S 减 D" value={<span className="num">{signed(s.s_d)}</span>} note={`t = ${num(s.s_d_t)}`} />
        <Tile label="护栏" value={<span className="num">{num(s.ex_s_t)} · {num(s.changed, 1)}%</span>} note="S 档超额的 t · 每月换档" />
        <Tile label="覆盖率" value={<span className="num">{num(s.coverage, 1)}%</span>} note={trials ? `同名试过 ${trials} 组参数` : undefined} />
      </div>
      <div className="panel">
        <div className="panel-head">
          <h2>过线了吗</h2>
          <Pass ok={s.passed} />
        </div>
        <ul className="checklist">
          {Object.entries(s.checks ?? {}).map(([k, ok]) => (
            <li key={k}>
              <span className={ok ? "up" : "down"}>{ok ? "✓" : "✗"}</span> {CHECK_NAME[k] ?? k}
            </li>
          ))}
        </ul>
        {trials && trials > 1 && <div className="meta" style={{ marginTop: 8 }}>试得越多，偶然过线的机会越大：同一个名字已经试过 {trials} 组参数。</div>}
      </div>
    </div>
  );
}

export function EvaluationCharts({ ev }: { ev: Evaluation }) {
  return (
    <div className="grid2">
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
