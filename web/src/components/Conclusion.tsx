/** The ruler's conclusion (each rule ticked or crossed) and a few evaluation charts. Shared by the backtest detail and the study detail.
 * Numbers are Terminal's KpiStrip, rules are Facts, pass or fail is a Pill. */
import type { Evaluation, Summary } from "../api/types";
import { GradeLines, Lines, MonthlyMain, YearlyBars } from "../charts";
import { Empty, Facts, KpiCell, KpiStrip, Panel, PanelHead } from "../design/ui";
import { num, signed } from "../lib/format";
import { Pass } from "./console";

const CHECK_NAME: Record<string, string> = {
  "main>0,t>=2": "Main metric > 0 and t ≥ 2",
  "两段都>0": "Both periods > 0 (2008–2020 and 2021 on)",
  "ex_s_t>-2": "Guardrail: t of S-grade average excess return > −2",
  "changed<25": "Guardrail: monthly grade change < 25%",
};

const tone = (v: number | null | undefined) => (v == null ? undefined : v > 0 ? "up" : v < 0 ? "down" : undefined);

export function Conclusion({ s, trials }: { s: Partial<Summary> | null | undefined; trials?: number | null }) {
  if (!s)
    return (
      <Panel flush>
        <Empty>No evaluation (the backtest didn't finish, or no evaluation was requested).</Empty>
      </Panel>
    );
  return (
    <div className="cx-stack">
      <KpiStrip columns={5}>
        <KpiCell label="Main metric (pp)" value={signed(s.main)} sub={`Newey-West t = ${num(s.main_t)}`} tone={tone(s.main)} size="lg" />
        <KpiCell label="Two periods" value={`${signed(s.main_2008_2020)} / ${signed(s.main_2021)}`} sub="2008–2020 / 2021 on" />
        <KpiCell label="S minus D" value={signed(s.s_d)} sub={`t = ${num(s.s_d_t)}`} tone={tone(s.s_d)} />
        <KpiCell label="Guardrails" value={`${num(s.ex_s_t)} · ${num(s.changed, 1)}%`} sub="S excess t · monthly grade change" />
        <KpiCell label="Coverage" value={`${num(s.coverage, 1)}%`} sub={trials ? `${trials} parameter sets tried under this name` : undefined} />
      </KpiStrip>
      <Panel flush>
        <PanelHead title="Did it pass?">
          <Pass ok={s.passed} />
        </PanelHead>
        <Facts
          rows={Object.entries(s.checks ?? {}).map(([k, ok]) => ({
            label: CHECK_NAME[k] ?? k,
            value: <span className={ok ? "c-up" : "c-down"}>{ok ? "✓ Passed" : "✗ Failed"}</span>,
            num: false,
          }))}
        />
        {trials && trials > 1 ? (
          <p className="ui-muted cx-foot">The more you try, the likelier a pass by chance: {trials} parameter sets have been tried under this name.</p>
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
        title="Grade changes and coverage"
        note="Each grading day: % of grades changed; number of stocks graded"
        data={ev.monthly.map((m) => ({ x: m.date.slice(0, 7), changed: m.changed, n: m.n }))}
        lines={[
          { key: "changed", name: "Grade change %" },
          { key: "n", name: "Stocks graded" },
        ]}
      />
    </div>
  );
}
