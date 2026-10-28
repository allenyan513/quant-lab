import { Link, useParams, useSearchParams } from "react-router-dom";
import { api, type NextStep, type Shadow, type ShadowBrief } from "@/api";
import { Code, PageHead, Waiting } from "@/components/page";
import { SeriesChart } from "@/components/series-chart";
import { Empty, KpiCell, KpiStrip, Panel, PanelFoot, PanelHead, Pill, type PillTone, Td, Th } from "@/design/ui";
import { fixed, int, pct, tone } from "@/lib/format";
import { useApi } from "@/lib/use-api";

const money = (v: number | null | undefined) => (v == null ? "—" : `$${int(Math.round(v))}`);

function state(p: ShadowBrief): [string, PillTone] {
  if (!p.ledger) return ["还没开始", "muted"];
  if (p.pending) return ["等成交", "warn"];
  return ["进行中", "up"];
}

/** What to run next, as the command lines to copy. */
function Next({ next }: { next: NextStep }) {
  return (
    <Panel flush>
      <PanelHead title="下一步" note="shadow run / mark 在命令行跑：账本要你检查以后提交" />
      <div className="lab-prose lab-pad">
        <p>{next.what}</p>
      </div>
      <Code>{next.commands.join("\n")}</Code>
      <PanelFoot>
        <span className="ui-meta">然后：{next.then}</span>
      </PanelFoot>
    </Panel>
  );
}

/** 影子账本: every strategy, its ledger if it has one, and what comes next. */
export function ShadowList() {
  const { data, error } = useApi(api.shadowList);
  if (!data) return <Waiting title="影子账本" error={error} />;
  return (
    <>
      <PageHead
        title="影子账本"
        sub={
          <>
            <b>只在本地记账，不碰券商。</b>同一个策略文件，每期在调仓日收盘后用当时的数据做决定，按下一个收盘价记成交，写进 <span className="num">ledger/</span> 并提交到 git：提交时间就是"事先写下"的证据。数据到{" "}
            <span className="num">{data.last_session}</span>。
          </>
        }
      />
      <Panel flush>
        <table>
          <thead>
            <tr>
              <Th>策略</Th>
              <Th>状态</Th>
              <Th align="right">净值</Th>
              <Th align="right">收益</Th>
              <Th>账记到</Th>
              <Th>下一步</Th>
            </tr>
          </thead>
          <tbody>
            {data.strategies.map((p) => {
              const [label, t] = state(p);
              return (
                <tr key={p.name}>
                  <Td num align="left">
                    {p.ledger ? (
                      <Link className="c-accent" to={`/shadow/${p.name}`}>
                        {p.name}
                      </Link>
                    ) : (
                      <Link className="c-text" to={`/strategies/${p.name}`}>
                        {p.name}
                      </Link>
                    )}
                    {p.first_decision && <div className="ui-meta">从 {p.first_decision} 起，{p.decisions} 期</div>}
                  </Td>
                  <Td>
                    <Pill tone={t}>{label}</Pill>
                  </Td>
                  <Td num>{money(p.nav)}</Td>
                  <Td num className={tone(p.return)}>{p.ledger ? pct(p.return, 2) : "—"}</Td>
                  <Td num align="left">{p.last_marked ?? "—"}</Td>
                  <Td>
                    {p.next.what}
                    {p.next.commands.map((c) => (
                      <div key={c} className="num ui-meta">
                        {c}
                      </div>
                    ))}
                  </Td>
                </tr>
              );
            })}
          </tbody>
        </table>
        <PanelFoot>
          <span className="ui-meta">
            账本目录 <span className="num">{data.root}</span>；第一期见 #24（10/30 收盘后）
          </span>
        </PanelFoot>
      </Panel>
    </>
  );
}

/** One ledger: NAV against the same backtest, each decision checked
 *  against the backtest's, orders, fills, holdings. */
export function ShadowPage() {
  const { name = "" } = useParams();
  const { data: p, error } = useApi(() => api.shadow(name), [name]);
  if (!p) return <Waiting title={name} error={error} what="账本（第一次要跑一遍同期回测，几秒）" />;
  const reg = p.registration;
  const c = p.compare;
  const last = (k: string) => (c ? ((c[k] ?? []) as (number | null)[]).at(-1) ?? null : null);
  const vsBt = last("paper") != null && last("backtest") != null ? last("paper")! - last("backtest")! : null;
  const vsEq = last("paper") != null && last("universe_equal") != null ? last("paper")! - last("universe_equal")! : null;
  return (
    <>
      <PageHead
        title={<span className="num">{p.name}</span>}
        back={{ to: "/shadow", label: "影子账本" }}
        sub={
          <>
            {String(reg.registered)} 登记 · 第一期 <span className="num">{reg.first_decision}</span> · 成交 <span className="num">{reg.fill}</span> · 本金{" "}
            <span className="num">{money(reg.account)}</span> · 代码 <span className="num">{String(reg.code_version ?? "—")}</span>
          </>
        }
      />
      <Panel flush>
        <KpiStrip columns={6}>
          <KpiCell label="净值" value={money(p.state.nav)} sub={`账记到 ${p.state.last_marked ?? "—"}`} />
          <KpiCell label="收益" value={pct(p.state.nav / reg.account - 1, 2)} tone={p.state.nav >= reg.account ? "up" : "down"} />
          <KpiCell label="vs 同期回测" value={pct(vsBt, 2)} sub="整数股、现金、成交价造成的差" />
          <KpiCell label="vs 股票池等权" value={pct(vsEq, 2)} tone={(vsEq ?? 0) >= 0 ? "up" : "down"} />
          <KpiCell label="现金" value={money(p.state.cash)} />
          <KpiCell label="持仓" value={p.positions.length} sub={p.state.pending ? `${p.state.pending} 的订单等成交` : undefined} />
        </KpiStrip>
      </Panel>

      <Next next={p.next} />

      <Panel flush>
        <PanelHead title="净值：影子账本 vs 同期回测 vs 股票池" note="都从第一期决定日的收盘 = 1 开始；回测是同一个策略文件在现在的数据上重跑" />
        {c ? (
          <SeriesChart
            x={c.date as string[]}
            series={[
              { key: "paper", name: "影子账本", values: c.paper as (number | null)[] },
              { key: "backtest", name: "同期回测", values: c.backtest as (number | null)[], dashed: true },
              { key: "universe_equal", name: "股票池等权", values: c.universe_equal as (number | null)[] },
              { key: "universe_size", name: "股票池市值加权", values: c.universe_size as (number | null)[] },
            ]}
            format={(v) => v.toFixed(3)}
            height={260}
          />
        ) : (
          <Empty>还没有记账：第一期的订单成交以后才有净值</Empty>
        )}
      </Panel>

      <Decisions p={p} />

      <Panel flush>
        <PanelHead title="当前持仓" note={`按 ${p.state.last_marked ?? "—"} 收盘的价值；仓位以美元记，每天按总收益增长`} />
        {p.positions.length ? (
          <table>
            <thead>
              <tr>
                <Th>代码</Th>
                <Th>公司</Th>
                <Th>行业</Th>
                <Th align="right">价值</Th>
                <Th align="right">权重</Th>
              </tr>
            </thead>
            <tbody>
              {p.positions.map((x) => (
                <tr key={x.sid}>
                  <Td num align="left">
                    <Link className="c-accent" to={`/companies/${x.sid}`}>
                      {x.ticker}
                    </Link>
                  </Td>
                  <Td>{x.name}</Td>
                  <Td>{x.sector}</Td>
                  <Td num>{money(x.value)}</Td>
                  <Td num>{pct(x.weight, 2, false)}</Td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <Empty>还没有持仓</Empty>
        )}
      </Panel>
    </>
  );
}

function Decisions({ p }: { p: Shadow }) {
  const [params, setParams] = useSearchParams();
  const day = params.get("date") ?? p.decisions[0]?.date;
  return (
    <>
      <Panel flush>
        <PanelHead title="每一期" note="点日期看这一期的决定、对账、订单和成交" />
        <table>
          <thead>
            <tr>
              <Th>决定日</Th>
              <Th align="right">订单</Th>
              <Th align="right">买 / 卖</Th>
              <Th>成交日</Th>
              <Th align="right">成交笔数</Th>
            </tr>
          </thead>
          <tbody>
            {p.decisions.map((d) => (
              <tr key={d.date} className={d.date === day ? "lab-picked" : undefined}>
                <Td num align="left">
                  <button type="button" className="lab-link num" onClick={() => setParams({ date: d.date }, { replace: true })}>
                    {d.date}
                  </button>
                </Td>
                <Td num>{d.orders}</Td>
                <Td num>
                  {d.buys} / {d.sells}
                </Td>
                <Td num align="left">{d.filled ?? "等成交"}</Td>
                <Td num>{d.fills}</Td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>
      {day && <DecisionPanel name={p.name} day={day} />}
    </>
  );
}

const CHECK: Record<string, [string, PillTone]> = {
  same: ["一致", "up"],
  weight: ["权重不同", "warn"],
  "paper only": ["只在账本", "down"],
  "backtest only": ["只在回测", "down"],
};

function DecisionPanel({ name, day }: { name: string; day: string }) {
  const { data: d, error } = useApi(() => api.shadowDecision(name, day), [name, day]);
  if (error) return <Panel><p className="c-down">{error}</p></Panel>;
  if (!d) return <Panel><p className="ui-meta">读取 {day} 的决定，和同一天的回测对账…</p></Panel>;
  const off = d.check?.rows.filter((r) => r.status !== "same") ?? [];
  return (
    <>
      <Panel flush>
        <PanelHead title={<>对账：<span className="num">{day}</span> 的决定 vs 同一天的回测</>} note="python -m qf shadow check（#26）：数据变了（市值重述、新的判定、晚到的财报）或代码变了，才会不一样" />
        {d.check ? (
          <>
            <KpiStrip columns={3}>
              <KpiCell label="一致" value={pct(d.check.same, 1, false)} tone={d.check.same === 1 ? "up" : "down"} sub={`${d.check.companies} 家公司`} />
              <KpiCell label="不一致" value={off.length} />
              <KpiCell label="订单 / 成交" value={`${d.orders.length} / ${d.fills.length}`} />
            </KpiStrip>
            {off.length ? (
              <table>
                <thead>
                  <tr>
                    <Th>代码</Th>
                    <Th>差别</Th>
                    <Th align="right">账本权重</Th>
                    <Th align="right">回测权重</Th>
                    <Th>现在在股票池里</Th>
                  </tr>
                </thead>
                <tbody>
                  {off.map((r) => (
                    <tr key={r.sid}>
                      <Td num align="left">
                        <Link className="c-accent" to={`/companies/${r.sid}`}>
                          {r.ticker ?? r.sid}
                        </Link>
                      </Td>
                      <Td>
                        <Pill tone={CHECK[r.status][1]}>{CHECK[r.status][0]}</Pill>
                      </Td>
                      <Td num>{pct(r.paper, 2, false)}</Td>
                      <Td num>{pct(r.backtest, 2, false)}</Td>
                      <Td>{r.in_universe ? "是" : "否"}</Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <Empty>每一家都和回测一致</Empty>
            )}
          </>
        ) : (
          <Empty>strategies/ 里没有这个策略，没法对账</Empty>
        )}
      </Panel>

      <div className="lab-cols">
        <Panel flush>
          <PanelHead title="订单" note={`ledger/${name}/orders/${day}.csv`} />
          {d.orders.length ? (
            <table>
              <thead>
                <tr>
                  <Th>代码</Th>
                  <Th>方向</Th>
                  <Th align="right">股数</Th>
                  <Th align="right">参考价</Th>
                </tr>
              </thead>
              <tbody>
                {d.orders.map((o) => (
                  <tr key={`${o.ticker}-${o.side}`}>
                    <Td num align="left">{o.ticker}</Td>
                    <Td>
                      <Pill tone={o.side === "BUY" ? "up" : "down"}>{o.side === "BUY" ? "买" : "卖"}</Pill>
                    </Td>
                    <Td num>{int(o.shares)}</Td>
                    <Td num>{fixed(o.ref_price)}</Td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <Empty>这一期没有订单</Empty>
          )}
        </Panel>
        <Panel flush>
          <PanelHead title="成交" note="按成交日收盘价，扣 P5 的成本" />
          {d.fills.length ? (
            <table>
              <thead>
                <tr>
                  <Th>日期</Th>
                  <Th>代码</Th>
                  <Th align="right">股数</Th>
                  <Th align="right">价格</Th>
                  <Th align="right">成本</Th>
                </tr>
              </thead>
              <tbody>
                {d.fills.map((f) => (
                  <tr key={`${f.sid}-${f.date}`}>
                    <Td num align="left">{f.date}</Td>
                    <Td num align="left">{f.ticker}</Td>
                    <Td num className={tone(f.shares)}>{int(f.shares)}</Td>
                    <Td num>{fixed(f.price)}</Td>
                    <Td num>{fixed(f.cost)}</Td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <Empty>还没有成交</Empty>
          )}
        </Panel>
      </div>
    </>
  );
}
