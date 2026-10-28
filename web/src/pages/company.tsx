import { useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { CartesianGrid, ComposedChart, Line, ResponsiveContainer, Scatter, Tooltip, XAxis, YAxis } from "recharts";
import { api, type Company } from "@/api";
import { PageHead, Waiting } from "@/components/page";
import { SeriesChart } from "@/components/series-chart";
import { Empty, Facts, KpiCell, KpiStrip, Panel, PanelHead, Pill, Segmented, Td, Th } from "@/design/ui";
import { C, MONO } from "@/lib/colors";
import { cap, fixed, pct, tone } from "@/lib/format";
import { useApi } from "@/lib/use-api";

/** 公司: search by ticker or name (GET /api/companies?q=). */
export function CompanySearch() {
  const [text, setText] = useState("");
  const { data } = useApi(() => (text.trim() ? api.search(text) : Promise.resolve([])), [text]);
  const go = useNavigate();
  return (
    <>
      <PageHead title="公司" sub="按代码或名字找；也可以从股票池、回测的持仓点进来" />
      <Panel flush>
        <PanelHead title="搜索">
          <input
            autoFocus
            className="lab-input"
            placeholder="AAPL、Dell、Cheniere…"
            value={text}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => e.key === "Enter" && data?.[0] && go(`/companies/${data[0].sid}`)}
          />
        </PanelHead>
        {data && data.length > 0 ? (
          <table>
            <thead>
              <tr>
                <Th>代码</Th>
                <Th>公司</Th>
                <Th>行业</Th>
                <Th align="right">最近市值</Th>
                <Th>最近一个月</Th>
              </tr>
            </thead>
            <tbody>
              {data.map((c) => (
                <tr key={c.sid}>
                  <Td num align="left">
                    <Link className="c-accent" to={`/companies/${c.sid}`}>
                      {c.ticker}
                    </Link>
                  </Td>
                  <Td>{c.name}</Td>
                  <Td>{c.sector}</Td>
                  <Td num>{c.mcap == null ? "—" : cap(c.mcap)}</Td>
                  <Td num align="left">{c.month}</Td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <Empty>{text.trim() ? "没有找到" : "输入代码或名字"}</Empty>
        )}
      </Panel>
    </>
  );
}

const RANGES = [
  { key: "1", label: "1 年" },
  { key: "3", label: "3 年" },
  { key: "all", label: "全部" },
] as const;

/** One company: price with each earnings surprise on it, market cap, the
 *  earnings and quarterly numbers, verdicts, and which backtests held it. */
const TIER_LABEL: Record<string, string> = { large: "大盘", mid: "中盘", small: "小盘" };

/** "大盘 · 第 123 名": its market-cap rank among the month's eligible companies
 *  (qf/data/sizes.py, the same tiers as 因子研究). */
function tierText(m: Company["monthly"], i: number) {
  const rank = (m.cap_rank ?? [])[i] as number | null;
  if (!(m.eligible ?? [])[i] || rank == null) return "不在股票池";
  const tier = (m.tier ?? [])[i] as string | null;
  return `${tier ? TIER_LABEL[tier] : "3000 名以后"} · 第 ${rank.toLocaleString()} 名`;
}

export function CompanyPage() {
  const { sid = "" } = useParams();
  const { data: c, error } = useApi(() => api.company(sid), [sid]);
  if (!c) return <Waiting title="公司" error={error} />;
  const m = c.monthly;
  const n = (m.month ?? []).length;
  const lastCap = (m.mcap ?? [])[n - 1] as number | null;
  return (
    <>
      <PageHead
        title={
          <>
            <span className="num">{c.ticker}</span> {c.name}
          </>
        }
        back={{ to: "/companies", label: "公司" }}
        sub={
          <>
            {c.sector} · {c.industry} · {c.exchange} · 在数据里 <span className="num">{c.first_month} → {c.last_month}</span> · sid <span className="num">{c.sid}</span>
          </>
        }
      />
      <Panel flush>
        <KpiStrip columns={4}>
          <KpiCell label={`市值（${String((m.month ?? [])[n - 1] ?? "—")}）`} value={lastCap == null ? "—" : cap(lastCap)} sub={tierText(m, n - 1)} />
          <KpiCell label="eligible" value={(m.eligible ?? [])[n - 1] ? "是" : "否"} />
          <KpiCell label="财报次数" value={c.earnings.length} sub={`最近 SUE ${fixed(c.earnings[c.earnings.length - 1]?.sue, 3, true)}`} />
          <KpiCell label="被回测持有" value={c.held.length ? `${c.held.length} 个回测` : "没有"} />
        </KpiStrip>
      </Panel>

      <PricePanel c={c} />

      <div className="lab-cols">
        <Panel flush>
          <PanelHead title="月底市值" note="P6 / FMP；在 100 亿门槛附近要看判定" />
          <SeriesChart x={(m.month ?? []) as string[]} series={[{ key: "mcap", name: "市值", values: (m.mcap ?? []) as (number | null)[] }]} format={cap} height={200} />
        </Panel>
        <Panel flush>
          <PanelHead title="市值判定和持有" />
          {c.reviews.length ? (
            <table>
              <tbody>
                {c.reviews.map((r, i) => (
                  <tr key={i}>
                    <Td>
                      <Pill tone={r.verdict === "wrong" ? "down" : "muted"}>{r.verdict}</Pill>
                    </Td>
                    <Td num align="left">
                      {r.first} → {r.last ?? "现在"}
                    </Td>
                    <Td>{r.reason}</Td>
                  </tr>
                ))}
              </tbody>
            </table>
          ) : (
            <Empty>没有人工判定（qf/data/cap_reviews.csv）</Empty>
          )}
          {c.held.length > 0 && (
            <Facts
              rows={c.held.map((h) => ({
                label: (
                  <Link className="c-accent" to={`/backtests/${h.run}`}>
                    {h.strategy}
                  </Link>
                ),
                value: `${h.dates.length} 次决策持有（${h.dates[0]} → ${h.dates[h.dates.length - 1]}）`,
              }))}
            />
          )}
        </Panel>
      </div>

      <Panel flush>
        <PanelHead title="财报" note="SUE = (实际 EPS − 预期) / 公告前两天的股价；ear = 公告前后三天的超额收益" />
        {c.earnings.length ? (
          <table>
            <thead>
              <tr>
                <Th>公告</Th>
                <Th>报告期</Th>
                <Th align="right">EPS 实际</Th>
                <Th align="right">EPS 预期</Th>
                <Th align="right">营收实际</Th>
                <Th align="right">营收预期</Th>
                <Th align="right">SUE</Th>
                <Th align="right">ear</Th>
              </tr>
            </thead>
            <tbody>
              {[...c.earnings].reverse().map((e) => (
                <tr key={e.announced}>
                  <Td num align="left">{e.announced}</Td>
                  <Td num align="left">{e.period_end}</Td>
                  <Td num>{fixed(e.eps_actual)}</Td>
                  <Td num>{fixed(e.eps_estimated)}</Td>
                  <Td num>{e.revenue_actual == null ? "—" : cap(e.revenue_actual)}</Td>
                  <Td num>{e.revenue_estimated == null ? "—" : cap(e.revenue_estimated)}</Td>
                  <Td num className={tone(e.sue)}>{fixed(e.sue, 3, true)}</Td>
                  <Td num className={tone(e.ear)}>{pct(e.ear)}</Td>
                </tr>
              ))}
            </tbody>
          </table>
        ) : (
          <Empty>没有财报记录</Empty>
        )}
      </Panel>

      <QuartersPanel c={c} />
    </>
  );
}

function PricePanel({ c }: { c: Company }) {
  const [range, setRange] = useState<"1" | "3" | "all">("3");
  const all = c.daily.date.map((d, i) => ({ d, close: c.daily.close[i] }));
  const from = range === "all" ? "" : new Date(Date.now() - Number(range) * 365.25 * 864e5).toISOString().slice(0, 10);
  const pts = all.filter((p) => p.d >= from);
  const idx = new Map(pts.map((p, i) => [p.d, i]));
  // Each announcement on the first session on or after it.
  const events = c.earnings
    .map((e) => {
      const day = pts.find((p) => p.d >= e.announced);
      return day && e.sue != null ? { d: day.d, close: day.close, sue: e.sue } : null;
    })
    .filter(Boolean) as { d: string; close: number | null; sue: number }[];
  const data = pts.map((p) => ({ ...p, up: null as number | null, down: null as number | null }));
  for (const e of events) {
    const i = idx.get(e.d);
    if (i != null) data[i][e.sue >= 0 ? "up" : "down"] = e.close;
  }
  const tick = { fontFamily: MONO, fontSize: 11, fill: C.muted };
  return (
    <Panel flush>
      <PanelHead title="股价（复权）和财报" note="绿点 = 正的 SUE，橙点 = 负的">
        <Segmented options={RANGES} value={range} onChange={setRange} />
      </PanelHead>
      {pts.length ? (
        <div className="lab-chart" style={{ height: 280 }}>
          <ResponsiveContainer width="100%" height="100%">
            <ComposedChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 8 }}>
              <CartesianGrid stroke={C.border2} vertical={false} />
              <XAxis dataKey="d" tick={tick} tickLine={false} axisLine={{ stroke: C.border }} minTickGap={48} />
              <YAxis tick={tick} tickLine={false} axisLine={false} width={56} domain={["auto", "auto"]} tickFormatter={(v) => Number(v).toFixed(0)} />
              <Tooltip formatter={(v, n) => [Number(v).toFixed(2), n === "close" ? "收盘" : "财报日"]} labelStyle={{ fontFamily: MONO }} contentStyle={{ border: `1px solid ${C.border}`, borderRadius: 8, fontFamily: MONO, fontSize: 12 }} />
              <Line dataKey="close" stroke={C.accent} strokeWidth={1.5} dot={false} isAnimationActive={false} connectNulls />
              <Scatter dataKey="up" fill={C.up} isAnimationActive={false} />
              <Scatter dataKey="down" fill={C.down} isAnimationActive={false} />
            </ComposedChart>
          </ResponsiveContainer>
        </div>
      ) : (
        <Empty>这段时间没有价格</Empty>
      )}
    </Panel>
  );
}

const Q_FIELDS: [string, string][] = [
  ["revenue", "营收"],
  ["grossProfit", "毛利"],
  ["operatingIncome", "营业利润"],
  ["netIncome", "净利润"],
  ["operatingCashFlow", "经营现金流"],
  ["freeCashFlow", "自由现金流"],
  ["totalAssets", "总资产"],
  ["totalDebt", "总负债（有息）"],
  ["totalStockholdersEquity", "股东权益"],
  ["weightedAverageShsOut", "加权股数"],
];

function QuartersPanel({ c }: { c: Company }) {
  const q = c.quarters;
  if (!q.length) return null;
  const money = (v: unknown) => (typeof v === "number" ? (Math.abs(v) >= 1e9 ? `${(v / 1e9).toFixed(2)}B` : `${(v / 1e6).toFixed(0)}M`) : "—");
  return (
    <Panel flush>
      <PanelHead title="最近 12 个季度" note="季报原始数字（美元）；known = 从哪个交易日起可以用" />
      <div className="lab-scroll">
        <table>
          <thead>
            <tr>
              <Th> </Th>
              {q.map((r) => (
                <Th key={String(r.period_end)} align="right">
                  {String(r.period_end).slice(0, 7)}
                </Th>
              ))}
            </tr>
          </thead>
          <tbody>
            {Q_FIELDS.map(([k, label]) => (
              <tr key={k}>
                <Td>{label}</Td>
                {q.map((r) => (
                  <Td num key={String(r.period_end)}>
                    {money(r[k])}
                  </Td>
                ))}
              </tr>
            ))}
            <tr>
              <Td>known</Td>
              {q.map((r) => (
                <Td num key={String(r.period_end)}>
                  {String(r.known ?? "—").slice(5)}
                </Td>
              ))}
            </tr>
          </tbody>
        </table>
      </div>
    </Panel>
  );
}
