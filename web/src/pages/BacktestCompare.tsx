/** 几个回测并排：结论一张表，月度主指标的累计值叠在一张图上。 */
import { Link, useSearchParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { BacktestCompare as C, Summary } from "../api/types";
import { Lines } from "../charts";
import { Empty, Load } from "../components/states";
import { PageHead, Pass } from "../components/ui";
import { num, signed } from "../lib/format";
import { params } from "./Backtests";

const ROWS: [string, (s: Summary) => React.ReactNode][] = [
  ["主指标", (s) => signed(s.main)],
  ["t", (s) => num(s.main_t)],
  ["2008–2020", (s) => signed(s.main_2008_2020)],
  ["2021 以后", (s) => signed(s.main_2021)],
  ["S 减 D", (s) => signed(s.s_d)],
  ["S 减 D 的 t", (s) => num(s.s_d_t)],
  ["S 档超额的 t", (s) => num(s.ex_s_t)],
  ["换档 %", (s) => num(s.changed, 1)],
  ["覆盖率 %", (s) => num(s.coverage, 1)],
  ["过线", (s) => <Pass ok={s.passed} />],
];

export default function BacktestCompare() {
  const [sp] = useSearchParams();
  const ids = sp.get("ids") ?? "";
  const q = useApi<C>(ids ? `/backtests/compare?ids=${encodeURIComponent(ids)}` : null);
  return (
    <>
      <PageHead title="回测对比">
        <Link to="/backtests">← 回测列表</Link>
      </PageHead>
      {!ids ? (
        <Empty>在回测列表里勾两个以上再来。</Empty>
      ) : (
        <Load q={q}>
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
              <div className="stack">
                <div className="panel flush">
                  <div className="table-wrap">
                    <table>
                      <thead>
                        <tr>
                          <th />
                          {c.backtests.map((b) => (
                            <th key={b.run_id} className="num">
                              <Link to={`/backtests/${b.run_id}`}>{b.run?.name ?? b.run_id}</Link>
                              <div className="meta" style={{ fontWeight: 400 }}>
                                {params(b.run?.params ?? {})}
                              </div>
                            </th>
                          ))}
                        </tr>
                      </thead>
                      <tbody>
                        {ROWS.map(([label, f]) => (
                          <tr key={label}>
                            <th>{label}</th>
                            {c.backtests.map((b) => (
                              <td key={b.run_id} className="num">
                                {b.summary ? f(b.summary) : "—"}
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
                <Lines
                  title="主指标的累计值"
                  note="每个评级日的主指标加起来，百分点"
                  size="tall"
                  zero
                  data={data}
                  lines={c.backtests.map((b) => ({ key: b.run_id, name: `${b.run?.name ?? ""} ${params(b.run?.params ?? {})}` }))}
                />
              </div>
            );
          }}
        </Load>
      )}
    </>
  );
}
