/** 单只证券的原始数据：属性、代码历史、价格（原始 / 复权可切换，拆股和分红标在图上）、市值、财报（每期各版本）。 */
import { useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { CartesianGrid, Line, LineChart, ReferenceLine, Tooltip, XAxis, YAxis } from "recharts";
import { useApi } from "../api/hooks";
import type { Security as S } from "../api/types";
import { ChartFrame, Lines, useTheme } from "../charts";
import { Table } from "../components/Table";
import { Empty, Load } from "../components/states";
import { KV, PageHead, Pill, Seg, Tabs } from "../components/ui";
import { money, num } from "../lib/format";
import { DATA_TABS } from "./Data";

const ITEMS = ["revenue", "net_income", "operating_income", "total_assets", "total_equity", "total_debt", "cfo", "fcf", "shares_diluted"];

export default function Security() {
  const { symbol } = useParams();
  const nav = useNavigate();
  const [text, setText] = useState(symbol ?? "");
  const q = useApi<S>(symbol ? `/data/securities/${encodeURIComponent(symbol)}` : null);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (text.trim()) nav(`/data/securities/${encodeURIComponent(text.trim().toUpperCase())}`);
  };
  return (
    <>
      <PageHead title="数据" sub="一只证券在数据仓库里的原始数据（全部可见）" />
      <Tabs items={DATA_TABS} />
      <form className="toolbar" onSubmit={submit}>
        <label className="field">
          代码（现在的或者用过的）
          <input value={text} onChange={(e) => setText(e.target.value)} placeholder="例如 SPY" style={{ width: 160 }} />
        </label>
        <button className="primary">查看</button>
      </form>
      {!symbol ? <Empty>输入一个代码。</Empty> : <Load q={q} rows={10}>{(s) => <Detail s={s} />}</Load>}
    </>
  );
}

function Detail({ s }: { s: S }) {
  const sec = s.security;
  return (
    <div className="stack">
      <div className="grid2">
        <div className="panel">
          <h2>
            {s.symbol} · {String(sec.name ?? "")}
          </h2>
          <KV
            items={[
              ["sid", s.sid],
              ["公司", sec.company_id],
              ["交易所", sec.exchange],
              ["类型", `${sec.security_type}${sec.is_adr ? "（ADR）" : ""}${sec.share_class ? ` · ${sec.share_class} 类` : ""}`],
              ["CIK", sec.cik],
              ["上市 / 最后一天", `${sec.first_date ?? "—"} → ${sec.last_date ?? "还在交易"}`],
            ]}
          />
        </div>
        <div className="panel">
          <h2>代码历史</h2>
          <Table
            rows={s.symbols}
            rowKey={(r) => r.start_date}
            cols={[
              { key: "start_date", title: "从", render: (r) => <span className="num">{r.start_date}</span> },
              { key: "end_date", title: "到", render: (r) => <span className="num">{r.end_date ?? "现在"}</span> },
              { key: "symbol_pub", title: "对外代码", render: (r) => <code>{r.symbol_pub}</code> },
              { key: "symbol_fmp", title: "FMP 代码", render: (r) => <code>{r.symbol_fmp}</code> },
            ]}
          />
        </div>
      </div>
      <PriceChart s={s} />
      <Lines
        title="市值（十亿美元）"
        size="small"
        data={s.market_cap.map((r) => ({ x: r.date, cap: r.market_cap == null ? null : r.market_cap / 1e9 }))}
        lines={[{ key: "cap", name: "市值" }]}
      />
      <div className="grid2">
        <div className="panel">
          <h2>拆股</h2>
          {s.splits.length ? s.splits.map((x) => <div key={x.date} className="num">{x.date} · 比例 {x.ratio}</div>) : <span className="muted">没有</span>}
        </div>
        <div className="panel">
          <h2>分红</h2>
          {s.dividends.length ? (
            <div className="num">{s.dividends.slice(-12).map((x) => `${x.ex_date} $${num(x.amount, 3)}`).join(" · ")}</div>
          ) : (
            <span className="muted">没有</span>
          )}
        </div>
      </div>
      <div className="panel flush">
        <div className="panel-head">
          <h2>最近 12 期季报（每期的各个版本）</h2>
          <span className="meta">金额是报表币种</span>
        </div>
        <Table
          rows={s.statements}
          rowKey={(r) => `${r.period_end}|${r.version}`}
          sort={{ key: "period_end", desc: true }}
          empty="没有财报。"
          cols={[
            { key: "period_end", title: "期末", render: (r) => <span className="num">{r.period_end}</span> },
            {
              key: "version",
              title: "版本",
              render: (r) => (
                <span className="inline">
                  <span className="num">{r.version}</span>
                  {r.restated && <Pill cls={r.latest ? "warn" : ""}>{r.latest ? "重述后" : "被重述"}</Pill>}
                </span>
              ),
            },
            { key: "fiscal_period", title: "财年", render: (r) => `${r.fiscal_year ?? ""} ${r.fiscal_period ?? ""}` },
            { key: "currency", title: "币种" },
            { key: "known_date", title: "可知日", render: (r) => <span className="num">{String(r.known_date ?? "")}{r.known_imputed ? "（估）" : ""}</span> },
            ...ITEMS.map((k) => ({
              key: k,
              title: k,
              num: true,
              render: (r: S["statements"][number]) => (k === "shares_diluted" ? num(r[k] as number, 0) : money(r[k] as number)),
            })),
          ]}
        />
      </div>
    </div>
  );
}

function PriceChart({ s }: { s: S }) {
  const t = useTheme();
  const [adj, setAdj] = useState<"raw" | "adj">("raw");
  const data = s.prices.map((p) => ({ x: p.date, v: adj === "raw" ? p.close : p.adj_close }));
  const first = data[0]?.x ?? "";
  return (
    <div className="stack" style={{ gap: 6 }}>
      <div className="inline">
        <Seg value={adj} onChange={setAdj} options={[{ value: "raw", label: "原始价" }, { value: "adj", label: "复权价" }]} />
        <span className="meta">竖线：红 = 拆股，灰 = 分红</span>
      </div>
      <ChartFrame title="收盘价（最近 250 个交易日）" size="tall">
        <LineChart data={data}>
          <CartesianGrid stroke={t.border} strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey="x" tick={{ fill: t.muted, fontSize: 11 }} stroke={t.border} minTickGap={24} />
          <YAxis tick={{ fill: t.muted, fontSize: 11 }} stroke={t.border} width={52} domain={["auto", "auto"]} />
          <Tooltip contentStyle={{ background: t.panel, border: `1px solid ${t.border}`, fontSize: 12 }} formatter={(v) => num(v as number)} />
          {s.splits.filter((x) => x.date >= first).map((x) => (
            <ReferenceLine key={x.date} x={x.date} stroke={t.down} label={{ value: `拆 ${x.ratio}`, fill: t.down, fontSize: 11 }} />
          ))}
          {s.dividends.filter((x) => x.ex_date >= first).map((x) => (
            <ReferenceLine key={x.ex_date} x={x.ex_date} stroke={t.muted} strokeDasharray="2 3" />
          ))}
          <Line dataKey="v" name={adj === "raw" ? "原始价" : "复权价"} stroke={t.accent} dot={false} isAnimationActive={false} />
        </LineChart>
      </ChartFrame>
    </div>
  );
}
