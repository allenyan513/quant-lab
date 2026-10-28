import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { active, api, type Ibkr, type IbkrOrders, type IbkrStatus } from "@/api";
import { Code, PageHead, Waiting } from "@/components/page";
import { SeriesChart } from "@/components/series-chart";
import { Empty, KpiCell, KpiStrip, Panel, PanelFoot, PanelHead, Pill, type PillTone, Td, Th } from "@/design/ui";
import { fixed, int, pct, tone, when } from "@/lib/format";
import { useApi, useReloadable } from "@/lib/use-api";
import { usePoll } from "@/lib/use-poll";

const money = (v: number | null | undefined) => (v == null ? "—" : `$${int(Math.round(v))}`);

const ORDERS: Record<IbkrOrders["status"], [string, PillTone]> = {
  proposed: ["等批准", "warn"],
  submitted: ["已发出", "accent"],
  partial: ["只发出一部分", "down"],
  done: ["已结束", "up"],
  expired: ["没发，过期", "muted"],
};

function OrdersPill({ status }: { status: IbkrOrders["status"] }) {
  const [label, t] = ORDERS[status];
  return <Pill tone={t}>{label}</Pill>;
}

/** IBKR 模拟盘: the strategies that trade on the IBKR paper account, and which account that is. */
export function IbkrList() {
  const { data, error } = useApi(api.ibkrList);
  if (!data) return <Waiting title="IBKR 模拟盘" error={error} />;
  const accounts = [...new Set(data.strategies.map((s) => s.account).filter((a): a is string => !!a))];
  return (
    <>
      <PageHead
        title="IBKR 模拟盘"
        sub={
          <>
            账户 <span className="num">{accounts.length ? accounts.join("、") : "第一次运行时从 IB Gateway 读"}</span>
            ：IBKR 的模拟账户，订单真的发到 IBKR、由 IBKR 撮合成交，钱是假的。收盘后做决定，下一个交易日收盘前在这里批准。账本在{" "}
            <span className="num">{data.root}</span>。
          </>
        }
      />
      <Panel flush>
        <table>
          <thead>
            <tr>
              <Th>策略</Th>
              <Th align="right">净值</Th>
              <Th align="right">收益</Th>
              <Th>账记到</Th>
              <Th>最新订单</Th>
            </tr>
          </thead>
          <tbody>
            {data.strategies.map((s) => (
              <tr key={s.name}>
                <Td num align="left">
                  <Link className="c-accent" to={`/ibkr-paper/${s.name}`}>
                    {s.name}
                  </Link>
                  <div className="ui-meta">{s.summary}</div>
                </Td>
                <Td num>{money(s.nav)}</Td>
                <Td num className={tone(s.return)}>{s.registered ? pct(s.return, 2) : "—"}</Td>
                <Td num align="left">{s.last_marked ?? "—"}</Td>
                <Td>{latest(s)}</Td>
              </tr>
            ))}
          </tbody>
        </table>
      </Panel>
    </>
  );
}

function latest(s: IbkrStatus) {
  if (!s.registered) return <span className="ui-meta">还没开始：打开它，运行第一次决定</span>;
  const o = s.latest_orders;
  if (!o) return "—";
  return (
    <>
      <OrdersPill status={o.status} /> <span className="num">{o.decided}</span> 的 {o.orders} 笔，成交日 <span className="num">{o.fill_session}</span>
    </>
  );
}

/** One daily strategy: today's orders and their checks, the button that
 *  sends them, then the sleeve's NAV, positions, order history and fills. */
export function IbkrPage() {
  const { name = "" } = useParams();
  const { data: d, error, reload } = useReloadable(() => api.ibkr(name), [name]);
  if (!d) return <Waiting title={name} error={error} what="账本" />;
  const capital = d.book?.capital ?? d.limits.capital;
  const last = d.marks?.at(-1);
  return (
    <>
      <PageHead
        title={<span className="num">{d.name}</span>}
        back={{ to: "/ibkr-paper", label: "IBKR 模拟盘" }}
        sub={
          d.book ? (
            <>
              {d.book.registered} 登记 · 账户 <span className="num">{d.book.account}</span> · 本金 <span className="num">{money(capital)}</span> · 订单{" "}
              <span className="num">{d.book.order_type}</span> · 代码 <span className="num">{String(d.book.code_version ?? "—")}</span>
            </>
          ) : (
            d.summary.split("\n")[0]
          )
        }
      />
      {d.registered && (
        <Panel flush>
          <KpiStrip columns={5}>
            <KpiCell label="净值" value={money(last?.nav)} sub={`账记到 ${d.state?.last_marked ?? "—"}`} />
            <KpiCell label="收益" value={last ? pct(last.nav / capital - 1, 2) : "—"} tone={last && last.nav < capital ? "down" : "up"} />
            <KpiCell label="现金" value={money(d.state?.cash)} />
            <KpiCell label="持仓" value={d.positions?.length ?? 0} />
            <KpiCell label="决定过" value={`${d.orders?.length ?? 0} 天`} />
          </KpiStrip>
        </Panel>
      )}

      <RunPanel d={d} onDone={reload} />
      {d.latest && <Today d={d} orders={d.latest} onChange={reload} />}

      {d.marks && d.marks.length > 1 && (
        <Panel flush>
          <PanelHead title="净值" note="每天按收盘价记账；本金 = 1" />
          <SeriesChart
            x={d.marks.map((m) => m.date)}
            series={[{ key: "nav", name: "策略账户", values: d.marks.map((m) => m.nav / capital) }]}
            format={(v) => v.toFixed(4)}
            height={220}
          />
        </Panel>
      )}

      {d.registered && <Positions d={d} />}
      {d.orders && d.orders.length > 0 && <History d={d} />}
      {d.fills && d.fills.length > 0 && <Fills d={d} />}

      <Panel flush>
        <PanelHead title="命令行" note="和页面上的按钮是同一个函数（qf/live/daily.py）" />
        <Code>{[d.commands.run, d.commands.submit, d.commands.sync].join("\n")}</Code>
        <PanelFoot>
          <span className="ui-meta">
            每笔上限 {pct(d.limits.max_order, 0, false)} 本金 · 最多 {d.limits.max_orders} 笔 · 小于 ${d.limits.min_trade} 的调整不做 · 策略最多占账户{" "}
            {pct(d.limits.max_sleeve, 0, false)} · 收盘前 {d.limits.cutoff_minutes} 分钟截止 · 价格在 {d.limits.data_ready} ET 以后才算当天的收盘
          </span>
        </PanelFoot>
      </Panel>
    </>
  );
}

/** 运行今天的决定: POST run, then ask about the job every second. */
function RunPanel({ d, onDone }: { d: Ibkr; onDone: () => void }) {
  const [job, setJob] = useState<string>();
  const [error, setError] = useState<string>();
  const start = () => {
    setError(undefined);
    api.ibkrRun(d.name).then(
      (j) => setJob(j.id),
      (e: Error) => setError(e.message),
    );
  };
  return (
    <Panel flush>
      <PanelHead title="收盘后：做决定" note="同步成交 → 从 FMP 补上数据仓库之后的收盘价（几分钟）→ 记账 → 出明天的订单" />
      <div className="lab-prose lab-pad">
        <p>
          {d.latest ? (
            <>
              最新一次决定在 <span className="num">{d.latest.decided}</span> 收盘。下一次在下一个交易日 {d.limits.data_ready} ET 以后。
            </>
          ) : (
            <>还没有决定过：第一次运行会登记账本（本金 {money(d.limits.capital)}），然后做第一次决定。</>
          )}
        </p>
      </div>
      <PanelFoot>
        {job ? (
          <JobLine id={job} onDone={onDone} />
        ) : (
          <button type="button" className="lab-button" onClick={start}>
            运行
          </button>
        )}
        {error && <span className="c-down">{error}</span>}
      </PanelFoot>
    </Panel>
  );
}

function JobLine({ id, onDone }: { id: string; onDone: () => void }) {
  const { data: j } = usePoll(() => api.ibkrJob(id), 1000, active, [id]);
  useEffect(() => {
    if (j && !active(j)) onDone();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [j?.status]);
  if (!j) return <span className="ui-meta">发起…</span>;
  if (active(j)) return <span className="ui-meta">在跑，{fixed(j.seconds, 0)} 秒（第一次要从 FMP 拉一个月的价格，五六分钟）</span>;
  if (j.status === "failed") return <Code>{j.error ?? "失败"}</Code>;
  const r = j.result!;
  return (
    <span>
      完成：同步到 {r.synced.new_fills} 笔新成交；
      {r.decided ? (
        <>
          {" "}
          <span className="num">{r.decided}</span> 的决定，{r.orders} 笔订单，成交日 <span className="num">{r.fill_session}</span>
        </>
      ) : (
        r.note
      )}
    </span>
  );
}

/** The newest orders: what they are, every check, and the one button. */
function Today({ d, orders, onChange }: { d: Ibkr; orders: IbkrOrders; onChange: () => void }) {
  const proposed = orders.status === "proposed";
  return (
    <Panel flush>
      <PanelHead
        title={
          <>
            订单：<span className="num">{orders.decided}</span> 收盘的决定 <OrdersPill status={orders.status} />
          </>
        }
        note={
          <>
            成交日 <span className="num">{orders.fill_session}</span> 收盘（{orders.order_type}）· 标记 <span className="num">{orders.ref}</span>
            {orders.submitted && (
              <>
                {" "}
                · {when(orders.submitted)} 由 {orders.by} 发出
              </>
            )}
          </>
        }
      />
      {orders.orders.length ? (
        <table>
          <thead>
            <tr>
              <Th>方向</Th>
              <Th>代码</Th>
              <Th align="right">股数</Th>
              <Th align="right">参考价</Th>
              <Th align="right">约金额</Th>
              {!proposed && <Th>IBKR 状态</Th>}
              {!proposed && <Th align="right">成交</Th>}
            </tr>
          </thead>
          <tbody>
            {orders.orders.map((x) => (
              <tr key={x.ticker}>
                <Td>
                  <Pill tone={x.side === "BUY" ? "up" : "down"}>{x.side === "BUY" ? "买" : "卖"}</Pill>
                </Td>
                <Td num align="left">
                  {x.ticker}
                </Td>
                <Td num>{int(x.shares)}</Td>
                <Td num>{fixed(x.ref_price)}</Td>
                <Td num>{money(x.shares * x.ref_price)}</Td>
                {!proposed && (
                  <Td>
                    {x.status ?? "—"}
                    {x.errors?.length ? <div className="c-down ui-meta">{x.errors.join("; ")}</div> : null}
                  </Td>
                )}
                {!proposed && <Td num>{x.filled ?? 0}</Td>}
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <Empty>这一天不用交易：目标持仓和现在一样（或者差得太少）</Empty>
      )}
      {proposed && orders.orders.length > 0 && <Approve name={d.name} orders={orders} onSent={onChange} />}
      {(orders.status === "submitted" || orders.status === "partial") && <SyncButton name={d.name} onSynced={onChange} />}
    </Panel>
  );
}

function Approve({ name, orders, onSent }: { name: string; orders: IbkrOrders; onSent: () => void }) {
  const { data: c, error, reload } = useReloadable(() => api.ibkrChecks(name), [name, orders.ref]);
  const [sending, setSending] = useState(false);
  const [sendError, setSendError] = useState<string>();
  const ok = c?.connected && c.checks?.every((x) => x.ok) && c.ref === orders.ref;
  const buys = orders.orders.filter((x) => x.side === "BUY").reduce((a, x) => a + x.shares * x.ref_price, 0);
  const sells = orders.orders.filter((x) => x.side === "SELL").reduce((a, x) => a + x.shares * x.ref_price, 0);
  const send = () => {
    if (!c?.connected) return;
    const what = `发送 ${orders.orders.length} 笔 ${orders.order_type} 订单到 ${c.account.account}？\n买约 ${money(buys)}，卖约 ${money(sells)}`;
    if (!window.confirm(what)) return;
    setSending(true);
    setSendError(undefined);
    api.ibkrSubmit(name, orders.ref).then(
      () => onSent(),
      (e: Error) => {
        setSendError(e.message);
        setSending(false);
        reload();
      },
    );
  };
  return (
    <>
      <PanelHead title="发单前的检查" note="连上 IB Gateway 现查：全部通过才能发；没有跳过检查的开关" as="h3" />
      {error && <p className="lab-error c-down">{error}</p>}
      {!c && !error && <p className="lab-error ui-meta">连 IB Gateway…</p>}
      {c && !c.connected && <p className="lab-error c-down">{c.error}</p>}
      {c?.connected && (
        <table>
          <tbody>
            {(c.checks ?? []).map((x) => (
              <tr key={x.check}>
                <Td>
                  <Pill tone={x.ok ? "up" : "down"}>{x.ok ? "通过" : "不通过"}</Pill>
                </Td>
                <Td>{x.check}</Td>
                <Td>
                  <span className="ui-meta">{x.detail}</span>
                </Td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <PanelFoot>
        <button type="button" className="lab-button" disabled={!ok || sending} onClick={send}>
          {sending ? "发送中…" : `批准并发送 ${orders.orders.length} 笔订单`}
        </button>
        <button type="button" className="lab-link" onClick={reload}>
          重新检查
        </button>
        {sendError && <span className="c-down">{sendError}</span>}
      </PanelFoot>
    </>
  );
}

function SyncButton({ name, onSynced }: { name: string; onSynced: () => void }) {
  const [busy, setBusy] = useState(false);
  const [msg, setMsg] = useState<string>();
  const go = () => {
    setBusy(true);
    api.ibkrSync(name).then(
      (r) => {
        setMsg(`新成交 ${r.new_fills} 笔`);
        setBusy(false);
        onSynced();
      },
      (e: Error) => {
        setMsg(e.message);
        setBusy(false);
      },
    );
  };
  return (
    <PanelFoot>
      <button type="button" className="lab-button" disabled={busy} onClick={go}>
        同步成交
      </button>
      <span className="ui-meta">MOC 单在成交日收盘成交；收盘以后同步，或者等晚上的运行一起同步。{msg}</span>
    </PanelFoot>
  );
}

function Positions({ d }: { d: Ibkr }) {
  return (
    <Panel flush>
      <PanelHead title="持仓" note="只算这个策略自己的股数（账户里别的持仓不算）；价格是最新一次决定用的收盘价" />
      {d.positions?.length ? (
        <table>
          <thead>
            <tr>
              <Th>代码</Th>
              <Th align="right">股数</Th>
              <Th align="right">收盘价</Th>
              <Th align="right">价值</Th>
            </tr>
          </thead>
          <tbody>
            {d.positions.map((p) => (
              <tr key={p.ticker}>
                <Td num align="left">
                  {p.ticker}
                </Td>
                <Td num>{int(p.shares)}</Td>
                <Td num>{fixed(p.price)}</Td>
                <Td num>{money(p.value)}</Td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <Empty>还没有持仓：第一批订单成交以后才有</Empty>
      )}
    </Panel>
  );
}

function History({ d }: { d: Ibkr }) {
  return (
    <Panel flush>
      <PanelHead title="每天的订单" />
      <table>
        <thead>
          <tr>
            <Th>决定日</Th>
            <Th>成交日</Th>
            <Th align="right">笔数</Th>
            <Th>状态</Th>
            <Th>发出</Th>
          </tr>
        </thead>
        <tbody>
          {d.orders!.map((o) => (
            <tr key={o.decided}>
              <Td num align="left">{o.decided}</Td>
              <Td num align="left">{o.fill_session}</Td>
              <Td num>{o.count}</Td>
              <Td>
                <OrdersPill status={o.status} />
              </Td>
              <Td num align="left">{o.submitted ? `${when(o.submitted)} · ${o.by}` : "—"}</Td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}

function Fills({ d }: { d: Ibkr }) {
  return (
    <Panel flush>
      <PanelHead title="成交" note="IBKR 的成交回报，带佣金；最近 100 笔" />
      <table>
        <thead>
          <tr>
            <Th>时间</Th>
            <Th>代码</Th>
            <Th align="right">股数</Th>
            <Th align="right">价格</Th>
            <Th align="right">佣金</Th>
            <Th>标记</Th>
          </tr>
        </thead>
        <tbody>
          {d.fills!.map((f) => (
            <tr key={f.exec_id}>
              <Td num align="left">{when(f.time)}</Td>
              <Td num align="left">{f.ticker}</Td>
              <Td num className={tone(f.shares)}>{int(f.shares)}</Td>
              <Td num>{fixed(f.price)}</Td>
              <Td num>{fixed(f.commission)}</Td>
              <Td num align="left">{f.ref}</Td>
            </tr>
          ))}
        </tbody>
      </table>
    </Panel>
  );
}

