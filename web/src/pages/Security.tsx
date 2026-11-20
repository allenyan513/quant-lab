/** 单只证券的原始数据：属性、代码历史、价格（原始 / 复权可切换，拆股和分红标在图上）、市值、财报（每期各版本）。 */
import { useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { CartesianGrid, Line, LineChart, ReferenceLine, Tooltip, XAxis, YAxis } from "recharts";
import { useApi } from "../api/hooks";
import type { Security as S } from "../api/types";
import { ChartFrame, Lines, useTokens } from "../charts";
import { Button, DataTable, fieldStyle, Load } from "../components/console";
import { PageSection } from "../design/public-chrome";
import { Field } from "../design/tool-ui";
import { Empty, Facts, Panel, PanelHead, Pill, Segmented } from "../design/ui";
import { money, num } from "../lib/format";
import { DataHead } from "./Data";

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
      <DataHead lede="一只证券的原始数据：价格、市值、拆股分红和财报" />
      <PageSection pad="bottom">
        <div className="cx-stack">
          <form className="cx-toolbar" onSubmit={submit}>
            <Field label="代码（现在的或者用过的）">
              <input value={text} onChange={(e) => setText(e.target.value)} placeholder="例如 SPY" style={{ ...fieldStyle, width: 160 }} />
            </Field>
            <Button kind="primary" type="submit">
              查看
            </Button>
          </form>
          {!symbol ? (
            <Panel flush>
              <Empty>输入一个代码。</Empty>
            </Panel>
          ) : (
            <Load q={q} what="证券">
              {(s) => <Detail s={s} />}
            </Load>
          )}
        </div>
      </PageSection>
    </>
  );
}

function Detail({ s }: { s: S }) {
  const sec = s.security;
  return (
    <div className="cx-stack">
      <div className="cx-cols-2 grid-2">
        <Panel flush>
          <PanelHead title={`${s.symbol} · ${String(sec.name ?? "")}`} />
          <Facts
            rows={[
              { label: "sid", value: s.sid },
              { label: "公司", value: String(sec.company_id ?? "—") },
              { label: "交易所", value: String(sec.exchange ?? "—"), num: false },
              { label: "类型", value: `${sec.security_type}${sec.is_adr ? "（ADR）" : ""}${sec.share_class ? ` · ${sec.share_class} 类` : ""}`, num: false },
              { label: "CIK", value: String(sec.cik ?? "—") },
              { label: "上市 / 最后一天", value: `${sec.first_date ?? "—"} → ${sec.last_date ?? "还在交易"}` },
            ]}
          />
        </Panel>
        <DataTable
          head={<PanelHead title="代码历史" />}
          rows={s.symbols}
          rowKey={(r) => r.start_date}
          cols={[
            { key: "start_date", title: "从", num: true },
            { key: "end_date", title: "到", num: true, render: (r) => r.end_date ?? "现在" },
            { key: "symbol_pub", title: "对外代码", render: (r) => <span className="num">{r.symbol_pub}</span> },
            { key: "symbol_fmp", title: "FMP 代码", render: (r) => <span className="num">{r.symbol_fmp}</span> },
          ]}
        />
      </div>
      <PriceChart s={s} />
      <Lines
        title="市值（十亿美元）"
        size="sm"
        data={s.market_cap.map((r) => ({ x: r.date, cap: r.market_cap == null ? null : r.market_cap / 1e9 }))}
        lines={[{ key: "cap", name: "市值" }]}
      />
      <div className="cx-cols-2 grid-2">
        <Panel flush>
          <PanelHead title="拆股" note={`${s.splits.length} 次`} />
          {s.splits.length ? <Facts rows={s.splits.map((x) => ({ label: x.date, value: `比例 ${x.ratio}` }))} /> : <Empty>没有</Empty>}
        </Panel>
        <Panel flush>
          <PanelHead title="分红" note={`共 ${s.dividends.length} 次，这里是最近 12 次`} />
          {s.dividends.length ? <Facts rows={s.dividends.slice(-12).reverse().map((x) => ({ label: x.ex_date, value: `$${num(x.amount, 3)}` }))} /> : <Empty>没有</Empty>}
        </Panel>
      </div>
      <DataTable
        head={<PanelHead title="最近 12 期季报（每期的各个版本）" note="金额是报表币种" />}
        rows={s.statements}
        rowKey={(r) => `${r.period_end}|${r.version}`}
        sort={{ key: "period_end", desc: true }}
        empty="没有财报。"
        cols={[
          { key: "period_end", title: "期末", num: true },
          {
            key: "version",
            title: "版本",
            render: (r) => (
              <span className="cx-inline">
                <span className="num">{r.version}</span>
                {r.restated && <Pill tone={r.latest ? "warn" : "muted"}>{r.latest ? "重述后" : "被重述"}</Pill>}
              </span>
            ),
          },
          { key: "fiscal_period", title: "财年", render: (r) => <span className="num">{`${r.fiscal_year ?? ""} ${r.fiscal_period ?? ""}`}</span> },
          { key: "currency", title: "币种", render: (r) => <span className="num">{String(r.currency ?? "")}</span> },
          { key: "known_date", title: "可知日", num: true, render: (r) => `${String(r.known_date ?? "")}${r.known_imputed ? "（估）" : ""}` },
          ...ITEMS.map((k) => ({
            key: k,
            title: k,
            num: true,
            render: (r: S["statements"][number]) => (k === "shares_diluted" ? num(r[k] as number, 0) : money(r[k] as number)),
          })),
        ]}
      />
    </div>
  );
}

function PriceChart({ s }: { s: S }) {
  const t = useTokens();
  const [adj, setAdj] = useState<"raw" | "adj">("raw");
  const data = s.prices.map((p) => ({ x: p.date, v: adj === "raw" ? p.close : p.adj_close }));
  const first = data[0]?.x ?? "";
  return (
    <div className="cx-stack-sm">
      <div className="cx-inline">
        <Segmented
          value={adj}
          onChange={setAdj}
          options={[
            { key: "raw", label: "原始价" },
            { key: "adj", label: "复权价" },
          ]}
        />
        <span className="ui-meta">竖线：橙红 = 拆股，灰 = 分红</span>
      </div>
      <ChartFrame title="收盘价（最近 250 个交易日）" size="lg">
        <LineChart data={data}>
          <CartesianGrid stroke={t.border} strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey="x" tick={{ fill: t.muted, fontSize: 11 }} stroke={t.border} minTickGap={24} />
          <YAxis tick={{ fill: t.muted, fontSize: 11 }} stroke={t.border} width={52} domain={["auto", "auto"]} />
          <Tooltip contentStyle={{ background: t.panel, border: `1px solid ${t.border}`, fontSize: 12 }} formatter={(v) => num(v as number)} />
          {s.splits
            .filter((x) => x.date >= first)
            .map((x) => (
              <ReferenceLine key={x.date} x={x.date} stroke={t.down} label={{ value: `拆 ${x.ratio}`, fill: t.down, fontSize: 11 }} />
            ))}
          {s.dividends
            .filter((x) => x.ex_date >= first)
            .map((x) => (
              <ReferenceLine key={x.ex_date} x={x.ex_date} stroke={t.muted2} strokeDasharray="2 3" />
            ))}
          <Line dataKey="v" name={adj === "raw" ? "原始价" : "复权价"} stroke={t.accent} dot={false} isAnimationActive={false} />
        </LineChart>
      </ChartFrame>
    </div>
  );
}
