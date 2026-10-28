import { Link } from "react-router-dom";
import { api } from "@/api";
import { MonthChart } from "@/components/month-chart";
import { Empty, KpiCell, KpiStrip, Panel, PanelFoot, PanelHead, Pill, Td, Th } from "@/design/ui";
import { cap, int, pct, tone, when } from "@/lib/format";
import { useApi } from "@/lib/use-api";

/** The strategy the first paper period runs (#24): shown when no ledger exists yet. */
const FIRST = "sue_large_caps";

/** 总览: what the store holds and how fresh it is (GET /api/status). */
export function Overview() {
  const { data: s, error } = useApi(api.status);
  if (error) return <Failed error={error} />;
  if (!s) return <Head sub="读取数据仓库…（第一次打开要加载月度面板，约几秒）" />;
  const u = s.universe;
  return (
    <>
      <Head sub={<>数据更新到 <span className="num">{s.sessions.last}</span> · 版本 <span className="num">{s.store.version}</span></>} />

      <Panel flush>
        <KpiStrip columns={5}>
          <KpiCell label="最新交易日" value={s.sessions.last} sub={`自 ${s.sessions.first}，${int(s.sessions.count)} 个交易日`} />
          <KpiCell label={`${s.latest.month} eligible`} value={int(s.latest.eligible)} sub={`共 ${int(s.latest.companies)} 家有价格`} />
          <KpiCell label={`${s.latest.month} 100 亿以上`} value={int(s.latest.large)} sub="SUE 策略的股票池" />
          <KpiCell label="待判定的可疑市值" value={s.latest.suspects.length} tone={s.latest.suspects.length ? "down" : "up"} sub={s.latest.month} />
          <KpiCell label="市值判定" value={`${s.reviews.wrong} / ${s.reviews.real}`} sub="wrong / real" />
        </KpiStrip>
      </Panel>

      <ShadowPanel />

      <div className="lab-cols">
        <Panel flush>
          <PanelHead title="每月 eligible 公司数" note="qf 自己的时点正确规则" />
          <MonthChart months={u.month} values={u.eligible} name="eligible" />
        </Panel>
        <Panel flush>
          <PanelHead title="每月 100 亿以上公司数" note="eligible 且市值 ≥ $10B" />
          <MonthChart months={u.month} values={u.large} name="100 亿以上" />
        </Panel>
      </div>

      <Panel flush>
        <PanelHead title={`${s.latest.month} 待判定的可疑市值`} note="和 qf data check-caps 是同一份清单" />
        {s.latest.suspects.length === 0 ? (
          <Empty>这个月没有需要看的市值。</Empty>
        ) : (
          <table>
            <thead>
              <tr>
                <Th>代码</Th>
                <Th align="right">市值</Th>
                <Th>原因</Th>
                <Th align="right">股数倍数</Th>
                <Th align="right">跳变倍数</Th>
              </tr>
            </thead>
            <tbody>
              {s.latest.suspects.map((x) => (
                <tr key={x.sid}>
                  <Td num align="left">{x.ticker}</Td>
                  <Td num align="right">{cap(x.mcap)}</Td>
                  <Td>
                    <Pill tone="warn">{x.why}</Pill>
                  </Td>
                  <Td num align="right">{x.shares_x ?? "—"}</Td>
                  <Td num align="right">{x.jump_x ?? "—"}</Td>
                </tr>
              ))}
            </tbody>
          </table>
        )}
        <PanelFoot>
          <span className="ui-meta">
            判定写进 qf/data/cap_reviews.csv：手改，或者在{" "}
            <Link className="c-accent" to="/data-quality">
              数据质量
            </Link>{" "}
            页点 wrong / real
          </span>
        </PanelFoot>
      </Panel>

      <div className="lab-cols">
        <Panel flush>
          <PanelHead title="数据集" note={s.store.root} />
          <table>
            <thead>
              <tr>
                <Th>名字</Th>
                <Th align="right">行数</Th>
                <Th>写入时间</Th>
              </tr>
            </thead>
            <tbody>
              {s.store.datasets.map((d) => (
                <tr key={d.name} title={`${d.note}${d.written ? ` · ${d.written}` : ""}`}>
                  <Td num align="left">{d.name}</Td>
                  <Td num align="right">{d.rows == null ? "—" : int(d.rows)}</Td>
                  <Td num align="left">{when(d.written)}</Td>
                </tr>
              ))}
            </tbody>
          </table>
        </Panel>
        <Panel flush>
          <PanelHead title="本地备份" note="data/qf_backup/，新的在上" />
          {s.backups.length === 0 ? (
            <Empty>还没有备份：python -m qf data backup</Empty>
          ) : (
            <table>
              <tbody>
                {s.backups.map((b, i) => (
                  <tr key={b}>
                    <Td num align="left">{b}</Td>
                    <Td align="right">{b.endsWith(s.store.version) ? <Pill tone="up">当前版本</Pill> : i === 0 ? <Pill tone="warn">不是当前版本</Pill> : null}</Td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          <PanelFoot>
            <span className="ui-meta">
              回测结果 <span className="num">{s.runs}</span> 个（runs/）
            </span>
          </PanelFoot>
        </Panel>
      </div>
    </>
  );
}

/** 影子账本 at a glance (GET /api/shadow): each ledger's NAV, or what starts the first one. */
function ShadowPanel() {
  const { data } = useApi(api.shadowList);
  if (!data) return null;
  const running = data.strategies.filter((p) => p.ledger);
  const first = data.strategies.find((p) => p.name === FIRST) ?? data.strategies[0];
  return (
    <Panel flush>
      <PanelHead title="影子账本" note="只在本地记账，不碰券商；ledger/：每期事先写下的决定、成交和净值">
        <Link className="chip" to="/shadow">
          影子账本 →
        </Link>
      </PanelHead>
      {running.length ? (
        <table>
          <thead>
            <tr>
              <Th>策略</Th>
              <Th align="right">净值</Th>
              <Th align="right">收益</Th>
              <Th>账记到</Th>
              <Th>下一步</Th>
            </tr>
          </thead>
          <tbody>
            {running.map((p) => (
              <tr key={p.name}>
                <Td num align="left">
                  <Link className="c-accent" to={`/shadow/${p.name}`}>
                    {p.name}
                  </Link>
                  {p.pending && (
                    <>
                      {" "}
                      <Pill tone="warn">等成交</Pill>
                    </>
                  )}
                </Td>
                <Td num>{p.nav == null ? "—" : `$${int(Math.round(p.nav))}`}</Td>
                <Td num className={tone(p.return)}>{pct(p.return, 2)}</Td>
                <Td num align="left">{p.last_marked ?? "—"}</Td>
                <Td>
                  {p.next.what}
                  <div className="num ui-meta">{p.next.commands.join("  →  ")}</div>
                </Td>
              </tr>
            ))}
          </tbody>
        </table>
      ) : (
        <div className="lab-prose lab-pad">
          <p>
            还没有账本。第一期（<span className="num">{first?.name}</span>，#24）：{first?.next.what}
          </p>
          {first && <p className="num ui-meta">{first.next.commands.join("  →  ")}</p>}
        </div>
      )}
    </Panel>
  );
}

function Head({ sub }: { sub: React.ReactNode }) {
  return (
    <header className="lab-head">
      <h1>总览</h1>
      <p>{sub}</p>
    </header>
  );
}

function Failed({ error }: { error: string }) {
  return (
    <>
      <Head sub="读不到 api" />
      <Panel>
        <p className="c-down">{error}</p>
        <p className="ui-meta">api 是 python -m qf web（开发时 python -m qf web --dev）。</p>
      </Panel>
    </>
  );
}
