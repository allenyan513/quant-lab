import { Link, useParams } from "react-router-dom";
import { api } from "@/api";
import { Code, PageHead, Waiting } from "@/components/page";
import { RunTable } from "@/components/run-table";
import { Empty, Facts, Panel, PanelHead, Pill, Td, Th } from "@/design/ui";
import { useApi } from "@/lib/use-api";

/** 策略: every Strategy in strategies/ (GET /api/strategies). */
export function Strategies() {
  const { data, error } = useApi(api.strategies);
  if (!data) return <Waiting title="策略" error={error} />;
  return (
    <>
      <PageHead title="策略" sub="strategies/ 里的每个策略文件；点进去看规则和回测" />
      <Panel flush>
        <table>
          <thead>
            <tr>
              <Th>名字</Th>
              <Th>做什么</Th>
              <Th>调仓 / 成交</Th>
              <Th align="right">回测</Th>
            </tr>
          </thead>
          <tbody>
            {data.map((s) => (
              <tr key={s.name}>
                <Td num align="left">
                  <Link className="c-accent" to={`/strategies/${s.name}`}>
                    {s.name}
                  </Link>
                </Td>
                <Td>{s.summary}</Td>
                <Td num align="left">
                  {s.schedule.replace("Schedule.", "")} / {s.fill}
                </Td>
                <Td num align="right">
                  {s.runs}
                </Td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>
    </>
  );
}

/** One strategy: description, params, each step's code, its backtests. */
export function StrategyPage() {
  const { name = "" } = useParams();
  const { data: s, error } = useApi(() => api.strategy(name), [name]);
  if (!s) return <Waiting title={name} error={error} />;
  return (
    <>
      <PageHead title={<span className="num">{s.name}</span>} sub={s.summary} back={{ to: "/strategies", label: "策略" }}>
        <Link to={`/backtests/new?strategy=${s.name}`} className="lab-button lab-button-link">
          发起回测
        </Link>
      </PageHead>

      <div className="lab-cols">
        <Panel>
          <PanelHead title="说明" note="文件开头的说明" />
          <div className="lab-prose">
            {s.description.split("\n\n").map((p, i) => (
              <p key={i}>{p.replace(/\n/g, " ")}</p>
            ))}
          </div>
        </Panel>
        <Panel>
          <PanelHead title="参数和设置" />
          <Facts
            rows={[
              ...Object.entries(s.params).map(([k, v]) => ({ label: k, value: String(v) })),
              { label: "调仓", value: s.schedule },
              { label: "成交", value: s.fill },
              { label: "登记家族", value: s.family },
              { label: "类", value: s.class },
            ]}
          />
        </Panel>
      </div>

      <section className="lab-steps" aria-label="规则">
        <h2 className="lab-h2">规则：引擎每个决策日按这个顺序调用</h2>
        {s.steps.map((st, i) => (
          <Panel flush key={st.step}>
            <PanelHead title={<>{i + 1}. <span className="num">{st.step}</span> — {st.what}</>} note={st.defined_in}>
              {!st.defined_in.startsWith("strategies.") && <Pill>来自基类</Pill>}
            </PanelHead>
            <Code>{st.source}</Code>
          </Panel>
        ))}
      </section>

      <Panel flush>
        <PanelHead title="回测" note={`runs/ 里 ${s.run_list.length} 个`} />
        {s.run_list.length ? (
          <RunTable runs={s.run_list} strategyColumn={false} />
        ) : (
          <Empty>
            还没有回测：点右上角"发起回测"，或者 <span className="num">python -m qf backtest {s.name} --start 2023-01-01 --end 2026-08-31</span>
          </Empty>
        )}
      </Panel>
    </>
  );
}
