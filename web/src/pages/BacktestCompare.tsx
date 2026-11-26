/** Several backtests side by side: one table of conclusions, and the cumulative value of the main monthly metric overlaid on one chart. */
import type { ReactNode } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { BacktestCompare as C, Summary } from "../api/types";
import { Lines } from "../charts";
import { Load, Pass } from "../components/console";
import { HeadAction, PageHead, PageSection } from "../design/public-chrome";
import { Empty, Panel, Td, Th, TdLabel } from "../design/ui";
import { num, signed } from "../lib/format";
import { params } from "./Backtests";
import { useBase } from "../lib/product";

const ROWS: [string, (s: Summary) => ReactNode][] = [
  ["Main metric", (s) => signed(s.main)],
  ["t", (s) => num(s.main_t)],
  ["2008–2020", (s) => signed(s.main_2008_2020)],
  ["2021 and later", (s) => signed(s.main_2021)],
  ["S minus D", (s) => signed(s.s_d)],
  ["t of S minus D", (s) => num(s.s_d_t)],
  ["t of S excess return", (s) => num(s.ex_s_t)],
  ["Grade change %", (s) => num(s.changed, 1)],
  ["Coverage %", (s) => num(s.coverage, 1)],
  ["Passed", (s) => <Pass ok={s.passed} />],
];

export default function BacktestCompare() {
  const base = useBase();
  const [sp] = useSearchParams();
  const ids = sp.get("ids") ?? "";
  const q = useApi<C>(ids ? `/backtests/compare?ids=${encodeURIComponent(ids)}` : null);
  return (
    <>
      <PageHead title="Compare backtests" lede="Conclusions side by side, with the main metric summed month by month" action={<HeadAction href={`${base}/backtests`}>All backtests</HeadAction>} />
      <PageSection pad="bottom">
        {!ids ? (
          <Panel flush>
            <Empty>Select two or more in the backtest list first.</Empty>
          </Panel>
        ) : (
          <Load q={q} what="backtests">
            {(c) => {
              const byDate = new Map<string, Record<string, unknown>>();
              for (const b of c.backtests) {
                let sum = 0;
                for (const m of b.monthly) {
                  sum += m.main ?? 0;
                  byDate.set(m.date, { ...(byDate.get(m.date) ?? { x: m.date.slice(0, 7) }), [b.run_id]: Math.round(sum * 100) / 100 });
                }
              }
              const data = [...byDate.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([, v]) => v);
              return (
                <div className="cx-stack">
                  <Panel flush>
                    <div className="x-scroll">
                      <table>
                        <thead>
                          <tr>
                            <Th />
                            {c.backtests.map((b) => (
                              <Th key={b.run_id} align="right">
                                <Link to={`${base}/backtests/${b.run_id}`} className="c-accent-ink">
                                  {b.run?.name ?? b.run_id} · {params(b.run?.params ?? {})}
                                </Link>
                              </Th>
                            ))}
                          </tr>
                        </thead>
                        <tbody>
                          {ROWS.map(([label, f]) => (
                            <tr key={label}>
                              <TdLabel>{label}</TdLabel>
                              {c.backtests.map((b) => (
                                <Td key={b.run_id} num>
                                  {b.summary ? f(b.summary) : "—"}
                                </Td>
                              ))}
                            </tr>
                          ))}
                        </tbody>
                      </table>
                    </div>
                  </Panel>
                  <Lines
                    title="Cumulative main metric"
                    note="Main metric summed over grading dates, percentage points"
                    size="lg"
                    zero
                    data={data}
                    lines={c.backtests.map((b) => ({ key: b.run_id, name: `${b.run?.name ?? ""} ${params(b.run?.params ?? {})}` }))}
                  />
                </div>
              );
            }}
          </Load>
        )}
      </PageSection>
    </>
  );
}
