import { useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { api, type Cols, type Run, type RunBrief } from "@/api";
import { Code, PageHead, Waiting } from "@/components/page";
import { RunTable } from "@/components/run-table";
import { SeriesChart } from "@/components/series-chart";
import { Empty, KpiCell, KpiStrip, Panel, PanelFoot, PanelHead, Pill, Segmented, Td, Th } from "@/design/ui";
import { cap, fixed, pct, tone } from "@/lib/format";
import { useApi } from "@/lib/use-api";
import { JobsPanel } from "@/pages/launch";

const BENCH_NAMES: Record<string, string> = { universe_equal: "股票池等权", universe_size: "股票池市值加权", SPY: "SPY" };
const bench = (k: string) => BENCH_NAMES[k] ?? k;
/** report.md's row names in Chinese, benchmarks named. */
const rowName = (row: string) =>
  row
    .replace("return / year", "年化收益")
    .replace("Sharpe (no rf)", "夏普")
    .replace("max drawdown", "最大回撤")
    .replace("active / month vs ", "超额 / 月 vs ")
    .replace("info ratio vs ", "信息比率 vs ")
    .replace(/universe_(equal|size)/, (k) => bench(k));

/** 回测: every run saved in runs/, pick two to compare; the jobs started here. */
export function Backtests() {
  const { data: first, error } = useApi(api.runs);
  const [fresh, setFresh] = useState<RunBrief[]>();
  const [picked, setPicked] = useState<string[]>([]);
  const go = useNavigate();
  const data = fresh ?? first;
  if (!data) return <Waiting title="回测" error={error} />;
  const pick = (id: string) => setPicked((p) => (p.includes(id) ? p.filter((x) => x !== id) : [...p, id].slice(-2)));
  return (
    <>
      <PageHead title="回测" sub="runs/ 里保存的每次回测，新的在上；勾两个可以并排对比">
        <div className="lab-head-x">
          <button type="button" className="chip" disabled={picked.length !== 2} onClick={() => go(`/backtests/compare?ids=${picked.join(",")}`)}>
            对比所选（{picked.length}/2）
          </button>
          <Link to="/backtests/new" className="lab-button lab-button-link">
            发起回测
          </Link>
        </div>
      </PageHead>
      <JobsPanel onFinish={() => api.runs().then(setFresh)} />
      <Panel flush>
        {data.length ? <RunTable runs={data} picked={picked} onPick={pick} /> : <Empty>还没有回测：点右上角"发起回测"，或者 python -m qf backtest NAME --start … --end …</Empty>}
        <PanelFoot>
          <span className="ui-meta">超额和 t 是相对主基准：和策略加权方式相同的股票池基准（等权策略比等权，市值加权策略比市值加权）；t 用 Newey-West（3 期）。</span>
        </PanelFoot>
      </Panel>
    </>
  );
}

function col(c: Cols, k: string) {
  return (c[k] ?? []) as (number | null)[];
}

/** 回测详情: everything report.md says, as charts and tables, plus the holdings. */
export function BacktestPage() {
  const { id = "" } = useParams();
  const { data: r, error } = useApi(() => api.run(id), [id]);
  if (!r) return <Waiting title="回测" error={error} what="回测结果" />;
  const benches = r.config.benchmarks.filter((b) => b in r.versus);
  const first = benches[0];
  const s = r.summary.strategy;
  const v = first ? r.versus[first] : undefined;
  const dates = r.nav.date as string[];
  return (
    <>
      <PageHead
        title={<Link to={`/strategies/${r.config.strategy.name}`} className="num">{r.config.strategy.name}</Link>}
        back={{ to: "/backtests", label: "回测" }}
        sub={
          <>
            <span className="num">{String(r.config.start)} → {String(r.config.end)}</span> · 股票池 <span className="num">{String(r.config.universe)}</span> · 成交{" "}
            <span className="num">{String(r.config.fill)}</span> · 数据 <span className="num">{String(r.config.data_version)}</span> · 代码{" "}
            <span className="num">{String(r.config.code_version)}</span>
          </>
        }
      />

      <Panel flush>
        <KpiStrip columns={6}>
          <KpiCell label="年化收益" value={pct(s["return / year"])} tone={(s["return / year"] ?? 0) > 0 ? "up" : "down"} sub={`${s.months} 个月`} />
          <KpiCell label="夏普（无风险利率不扣）" value={fixed(s["Sharpe (no rf)"])} />
          <KpiCell label="最大回撤" value={pct(s["max drawdown"])} tone="down" />
          <KpiCell label={`超额 / 月 vs ${first ? bench(first) : "—"}`} value={pct(v?.["active / month"], 2)} tone={(v?.["active / month"] ?? 0) > 0 ? "up" : "down"} sub={`t ${fixed(v?.["NW t"], 1, true)}`} />
          <KpiCell label="信息比率" value={fixed(v?.["info ratio"])} sub={`领先 ${pct(v?.["months ahead"], 0, false)} 的月份`} />
          <KpiCell label="换手 / 年" value={pct(r.costs.turnover_year, 0, false)} sub={`成本合计 ${pct(r.costs.total, 2, false)}`} />
        </KpiStrip>
      </Panel>

      <Panel flush>
        <PanelHead title="净值" note="起点 = 1；股票池基准持有同一个股票池，SPY 从第一次成交起买入持有，都不扣成本" />
        <SeriesChart
          x={dates}
          series={[{ key: "strategy", name: "策略", values: col(r.nav, "strategy") }, ...benches.map((b) => ({ key: b, name: bench(b), values: col(r.nav, b), dashed: true }))]}
          format={(x) => x.toFixed(2)}
          height={280}
        />
      </Panel>

      <div className="lab-cols">
        <Panel flush>
          <PanelHead title="回撤" note="距最高点" />
          <SeriesChart x={dates} series={[{ key: "strategy", name: "策略", values: col(r.drawdown, "strategy") }]} format={(x) => pct(x, 0)} height={200} />
        </Panel>
        <Panel flush>
          <PanelHead title="滚动 12 个月超额" note={first ? `vs ${bench(first)}` : undefined} />
          {r.rolling && first ? (
            <SeriesChart
              x={r.rolling.date as string[]}
              series={[{ key: "a", name: "超额", values: col(r.rolling, `active vs ${first}`) }]}
              format={(x) => pct(x, 0)}
              height={200}
              zero
            />
          ) : (
            <Empty>这次回测没有存分析（旧版本的 runs/）。</Empty>
          )}
        </Panel>
      </div>

      <div className="lab-cols">
        <Panel flush>
          <PanelHead title="收益" />
          <table>
            <thead>
              <tr>
                <Th> </Th>
                <Th align="right">年化</Th>
                <Th align="right">波动</Th>
                <Th align="right">夏普</Th>
                <Th align="right">最大回撤</Th>
              </tr>
            </thead>
            <tbody>
              {Object.entries(r.summary).map(([k, x]) => (
                <tr key={k}>
                  <Td>{k === "strategy" ? "策略" : bench(k)}</Td>
                  <Td num>{pct(x["return / year"])}</Td>
                  <Td num>{pct(x["vol / year"], 1, false)}</Td>
                  <Td num>{fixed(x["Sharpe (no rf)"])}</Td>
                  <Td num>{pct(x["max drawdown"])}</Td>
                </tr>
              ))}
            </tbody>
          </table>
          <table>
            <thead>
              <tr>
                <Th>逐年</Th>
                <Th align="right">策略</Th>
                {benches.map((b) => (
                  <Th key={b} align="right">
                    {bench(b)}
                  </Th>
                ))}
                <Th align="right">月数</Th>
              </tr>
            </thead>
            <tbody>
              {r.by_year.map((y) => (
                <tr key={String(y.year)}>
                  <Td num align="left">{y.year}</Td>
                  <Td num className={tone(y.strategy)}>{pct(y.strategy)}</Td>
                  {benches.map((b) => (
                    <Td num key={b}>
                      {pct(y[b])}
                    </Td>
                  ))}
                  <Td num>{y.months}</Td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
        <Panel flush>
          <PanelHead title="和基准比" note="超额 = 策略 − 基准，扣了策略的成本" />
          <table>
            <thead>
              <tr>
                <Th> </Th>
                <Th align="right">超额 / 月</Th>
                <Th align="right">t</Th>
                <Th align="right">信息比率</Th>
                <Th align="right">领先月份</Th>
              </tr>
            </thead>
            <tbody>
              {benches.map((b) => (
                <tr key={b}>
                  <Td>{bench(b)}</Td>
                  <Td num className={tone(r.versus[b]["active / month"])}>{pct(r.versus[b]["active / month"], 2)}</Td>
                  <Td num>{fixed(r.versus[b]["NW t"], 1, true)}</Td>
                  <Td num>{fixed(r.versus[b]["info ratio"])}</Td>
                  <Td num>{pct(r.versus[b]["months ahead"], 0, false)}</Td>
                </tr>
              ))}
            </tbody>
          </table>
          {r.confidence && (
            <table>
              <thead>
                <tr>
                  <Th>90% 区间（自助法）</Th>
                  <Th align="right">估计</Th>
                  <Th align="right">低</Th>
                  <Th align="right">高</Th>
                </tr>
              </thead>
              <tbody>
                {r.confidence.map((c) => {
                  const isPct = !/Sharpe|ratio/.test(c.row);
                  const f = (x: number | null) => (isPct ? pct(x, 2) : fixed(x));
                  return (
                    <tr key={c.row}>
                      <Td>{rowName(c.row)}</Td>
                      <Td num>{f(c.estimate)}</Td>
                      <Td num className={tone(c.low)}>{f(c.low)}</Td>
                      <Td num>{f(c.high)}</Td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          )}
          {r.trials && (
            <PanelFoot>
              <span className="ui-meta">
                试过的版本：家族 <span className="num">{r.trials.family}</span> 共 <span className="num">{r.trials.versions}</span> 个版本、
                <span className="num">{r.trials.runs}</span> 次运行；策略 DSR <span className="num">{pct(r.trials.deflated.strategy?.DSR, 0, false)}</span>
              </span>
            </PanelFoot>
          )}
        </Panel>
      </div>

      {r.styles_active && (
        <div className="lab-cols">
          <Panel flush>
            <PanelHead title="风格主动暴露" note={`加权 z 分数，减去 ${first ? bench(first) : "基准"}`} />
            <SeriesChart
              x={r.styles_active.date as string[]}
              series={Object.keys(r.styles_active).filter((k) => k !== "date").map((k) => ({ key: k, name: k, values: col(r.styles_active!, k) }))}
              format={(x) => x.toFixed(2)}
              height={240}
              zero
            />
          </Panel>
          <Panel flush>
            <PanelHead title="收益归因（Brinson）" note="每月平均，行业配置 / 选股 / 交互" />
            {r.attribution ? (
              <table>
                <thead>
                  <tr>
                    <Th> </Th>
                    <Th align="right">配置</Th>
                    <Th align="right">选股</Th>
                    <Th align="right">交互</Th>
                    <Th align="right">合计</Th>
                  </tr>
                </thead>
                <tbody>
                  {r.attribution.map((a) => (
                    <tr key={a.row}>
                      <Td>{a.row}</Td>
                      <Td num className={tone(a.allocation)}>{pct(a.allocation, 2)}</Td>
                      <Td num className={tone(a.selection)}>{pct(a.selection, 2)}</Td>
                      <Td num className={tone(a.interaction)}>{pct(a.interaction, 2)}</Td>
                      <Td num className={tone(a.total)}>{pct(a.total, 2)}</Td>
                    </tr>
                  ))}
                </tbody>
              </table>
            ) : (
              <Empty>没有归因。</Empty>
            )}
          </Panel>
        </div>
      )}

      {r.sectors_active && <SectorHeat cols={r.sectors_active} />}

      <HoldingsPanel run={r} />

      <Panel flush>
        <PanelHead title="设置" note="runs/<id>/run.json" />
        <Code>{JSON.stringify(r.config, null, 2)}</Code>
      </Panel>
    </>
  );
}

/** Active sector weights: the average over the run and the latest decision. */
function SectorHeat({ cols }: { cols: Cols }) {
  const keys = Object.keys(cols).filter((k) => k !== "date");
  const n = (cols.date ?? []).length;
  const avg = (k: string) => col(cols, k).reduce<number>((a, b) => a + (b ?? 0), 0) / Math.max(n, 1);
  const last = (k: string) => col(cols, k)[n - 1] ?? 0;
  const order = [...keys].sort((a, b) => avg(b) - avg(a));
  return (
    <Panel flush>
      <PanelHead title="行业主动权重" note="策略的行业权重 − 基准的，正 = 超配" />
      <table>
        <thead>
          <tr>
            <Th>行业</Th>
            <Th align="right">平均</Th>
            <Th align="right">最近一次（{String((cols.date ?? [])[n - 1] ?? "")}）</Th>
            <Th> </Th>
          </tr>
        </thead>
        <tbody>
          {order.map((k) => (
            <tr key={k}>
              <Td>{k}</Td>
              <Td num className={tone(avg(k))}>{pct(avg(k))}</Td>
              <Td num className={tone(last(k))}>{pct(last(k))}</Td>
              <Td>
                <span className="lab-bar" style={{ width: `${Math.min(Math.abs(avg(k)) * 400, 100)}%` }} data-tone={avg(k) >= 0 ? "up" : "down"} />
              </Td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}

/** One decision's portfolio and trades, any decision date. */
function HoldingsPanel({ run }: { run: Run }) {
  const [date, setDate] = useState<string | undefined>(undefined);
  const [view, setView] = useState<"holdings" | "trades">("holdings");
  const { data: h, error } = useApi(() => api.holdings(run.id, date), [run.id, date]);
  const count = (a: string) => h?.trades.filter((t) => t.action === a).length ?? 0;
  return (
    <Panel flush>
      <PanelHead title="持仓和交易" note={h ? `${h.date}：${h.holdings.length} 只；买 ${count("buy")}、卖 ${count("sell")}、调 ${count("resize")}` : undefined}>
        <select className="lab-select num" value={h?.date ?? ""} onChange={(e) => setDate(e.target.value)} aria-label="决策日">
          {[...run.decisions].reverse().map((d) => (
            <option key={d} value={d}>
              {d}
            </option>
          ))}
        </select>
        <Segmented options={[{ key: "holdings", label: "持仓" }, { key: "trades", label: "交易" }] as const} value={view} onChange={setView} />
      </PanelHead>
      {error && <Empty>{error}</Empty>}
      {h && view === "holdings" && (
        <table>
          <thead>
            <tr>
              <Th>代码</Th>
              <Th>公司</Th>
              <Th>行业</Th>
              <Th align="right">市值</Th>
              <Th align="right">SUE</Th>
              <Th align="right">权重</Th>
            </tr>
          </thead>
          <tbody>
            {h.holdings.map((x) => (
              <tr key={x.sid}>
                <Td num align="left">
                  <Link className="c-accent" to={`/companies/${x.sid}`}>
                    {x.ticker ?? x.sid}
                  </Link>
                </Td>
                <Td>{x.name}</Td>
                <Td>{x.sector}</Td>
                <Td num>{x.mcap == null ? "—" : cap(x.mcap)}</Td>
                <Td num>{fixed(x.sue, 3, true)}</Td>
                <Td num>{pct(x.weight, 2, false)}</Td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {h && view === "trades" && (
        <table>
          <thead>
            <tr>
              <Th>动作</Th>
              <Th>代码</Th>
              <Th>公司</Th>
              <Th align="right">之前</Th>
              <Th align="right">之后</Th>
              <Th align="right">SUE</Th>
            </tr>
          </thead>
          <tbody>
            {h.trades.map((x) => (
              <tr key={x.sid}>
                <Td>
                  <Pill tone={x.action === "buy" ? "up" : x.action === "sell" ? "down" : "muted"}>{{ buy: "买入", sell: "卖出", resize: "调整" }[x.action]}</Pill>
                </Td>
                <Td num align="left">
                  <Link className="c-accent" to={`/companies/${x.sid}`}>
                    {x.ticker ?? x.sid}
                  </Link>
                </Td>
                <Td>{x.name}</Td>
                <Td num>{pct(x.before, 2, false)}</Td>
                <Td num>{pct(x.after, 2, false)}</Td>
                <Td num>{fixed(x.sue, 3, true)}</Td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </Panel>
  );
}

/** 对比: two runs side by side, their curves on one chart. */
export function Compare() {
  const [params] = useSearchParams();
  const ids = (params.get("ids") ?? "").split(",").filter(Boolean).slice(0, 2);
  const a = useApi(() => (ids[0] ? api.run(ids[0]) : Promise.reject(new Error("没有选回测"))), [ids[0]]);
  const b = useApi(() => (ids[1] ? api.run(ids[1]) : Promise.reject(new Error("要选两个回测"))), [ids[1]]);
  if (!a.data || !b.data) return <Waiting title="对比" error={a.error ?? b.error} what="两次回测" />;
  const runs = [a.data, b.data];
  const label = (r: Run) => `${r.config.strategy.name} ${r.id.slice(9, 15)}`;
  // Both curves on the dates both runs have.
  const dates = (runs[0].nav.date as string[]).filter((d) => (runs[1].nav.date as string[]).includes(d));
  const navOn = (r: Run) => {
    const idx = new Map((r.nav.date as string[]).map((d, i) => [d, i]));
    const v = col(r.nav, "strategy");
    const base = v[idx.get(dates[0])!] ?? 1;
    return dates.map((d) => (v[idx.get(d)!] ?? NaN) / base);
  };
  const rows: [string, (r: Run) => string][] = [
    ["区间", (r) => `${r.config.start} → ${r.config.end}`],
    ["股票池 / 成交", (r) => `${r.config.universe} / ${r.config.fill}`],
    ["年化收益", (r) => pct(r.summary.strategy["return / year"])],
    ["夏普", (r) => fixed(r.summary.strategy["Sharpe (no rf)"])],
    ["最大回撤", (r) => pct(r.summary.strategy["max drawdown"])],
    ["超额 / 月（vs 主基准）", (r) => pct(r.headline.active_month, 2)],
    ["t", (r) => fixed(r.headline.active_t, 1, true)],
    ["换手 / 年", (r) => pct(r.costs.turnover_year, 0, false)],
    ["参数", (r) => JSON.stringify(r.config.strategy.params)],
  ];
  return (
    <>
      <PageHead title="对比" back={{ to: "/backtests", label: "回测" }} sub="两次回测的策略净值，从两者都有的第一天起算" />
      <Panel flush>
        <SeriesChart x={dates} series={runs.map((r, i) => ({ key: `r${i}`, name: label(r), values: navOn(r) }))} format={(x) => x.toFixed(2)} height={280} />
      </Panel>
      <Panel flush>
        <table>
          <thead>
            <tr>
              <Th> </Th>
              {runs.map((r) => (
                <Th key={r.id}>
                  <Link className="c-accent" to={`/backtests/${r.id}`}>
                    {label(r)}
                  </Link>
                </Th>
              ))}
            </tr>
          </thead>
          <tbody>
            {rows.map(([k, f]) => (
              <tr key={k}>
                <Td>{k}</Td>
                {runs.map((r) => (
                  <Td num align="left" key={r.id}>
                    {f(r)}
                  </Td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>
    </>
  );
}
