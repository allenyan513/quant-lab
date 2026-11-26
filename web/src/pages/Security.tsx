/** Raw data of one security: attributes, ticker history, prices (raw / adjusted switch, splits and dividends marked on the chart), market cap, earnings (every version of each period). */
import { useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { CartesianGrid, Line, LineChart, ReferenceLine, Tooltip, XAxis, YAxis } from "recharts";
import { useApi } from "../api/hooks";
import type { Security as S } from "../api/types";
import { ChartFrame, Lines, useTokens } from "../charts";
import { Button, DataTable, fieldStyle, InlineField, Load, Tools } from "../components/console";
import { PageSection } from "../design/public-chrome";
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
      <DataHead lede="Raw data for one security: prices, market cap, splits, dividends and statements" />
      <PageSection pad="bottom">
        <div className="cx-stack">
          <form onSubmit={submit}>
            <Tools>
              <InlineField label="Symbol (current or former)">
                <input value={text} onChange={(e) => setText(e.target.value)} placeholder="e.g. SPY, press Enter" style={{ ...fieldStyle, width: 160 }} />
              </InlineField>
              <Button type="submit">Look up</Button>
            </Tools>
          </form>
          {!symbol ? (
            <Panel flush>
              <Empty>Enter a symbol.</Empty>
            </Panel>
          ) : (
            <Load q={q} what="security">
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
              { label: "Company", value: String(sec.company_id ?? "—") },
              { label: "Exchange", value: String(sec.exchange ?? "—"), num: false },
              { label: "Type", value: `${sec.security_type}${sec.is_adr ? " (ADR)" : ""}${sec.share_class ? ` · class ${sec.share_class}` : ""}`, num: false },
              { label: "CIK", value: String(sec.cik ?? "—") },
              { label: "Listed / last day", value: `${sec.first_date ?? "—"} → ${sec.last_date ?? "still trading"}` },
            ]}
          />
        </Panel>
        <DataTable
          head={<PanelHead title="Symbol history" />}
          rows={s.symbols}
          rowKey={(r) => r.start_date}
          cols={[
            { key: "start_date", title: "From", num: true },
            { key: "end_date", title: "To", num: true, render: (r) => r.end_date ?? "now" },
            { key: "symbol_pub", title: "Public symbol", render: (r) => <span className="num">{r.symbol_pub}</span> },
            { key: "symbol_fmp", title: "FMP symbol", render: (r) => <span className="num">{r.symbol_fmp}</span> },
          ]}
        />
      </div>
      <PriceChart s={s} />
      <Lines
        title="Market cap ($B)"
        size="sm"
        data={s.market_cap.map((r) => ({ x: r.date, cap: r.market_cap == null ? null : r.market_cap / 1e9 }))}
        lines={[{ key: "cap", name: "Market cap" }]}
      />
      <div className="cx-cols-2 grid-2">
        <Panel flush>
          <PanelHead title="Splits" note={`${s.splits.length}`} />
          {s.splits.length ? <Facts rows={s.splits.map((x) => ({ label: x.date, value: `Ratio ${x.ratio}` }))} /> : <Empty>None</Empty>}
        </Panel>
        <Panel flush>
          <PanelHead title="Dividends" note={`${s.dividends.length} in all; latest 12 shown`} />
          {s.dividends.length ? <Facts rows={s.dividends.slice(-12).reverse().map((x) => ({ label: x.ex_date, value: `$${num(x.amount, 3)}` }))} /> : <Empty>None</Empty>}
        </Panel>
      </div>
      <DataTable
        head={<PanelHead title="Last 12 quarterly statements (every version of each)" note="Amounts in reporting currency" />}
        rows={s.statements}
        rowKey={(r) => `${r.period_end}|${r.version}`}
        sort={{ key: "period_end", desc: true }}
        empty="No statements."
        cols={[
          { key: "period_end", title: "Period end", num: true },
          {
            key: "version",
            title: "Version",
            render: (r) => (
              <span className="cx-inline">
                <span className="num">{r.version}</span>
                {r.restated && <Pill tone={r.latest ? "warn" : "muted"}>{r.latest ? "Restated" : "Superseded"}</Pill>}
              </span>
            ),
          },
          { key: "fiscal_period", title: "Fiscal period", render: (r) => <span className="num">{`${r.fiscal_year ?? ""} ${r.fiscal_period ?? ""}`}</span> },
          { key: "currency", title: "Currency", render: (r) => <span className="num">{String(r.currency ?? "")}</span> },
          { key: "known_date", title: "Known date", num: true, render: (r) => `${String(r.known_date ?? "")}${r.known_imputed ? " (est.)" : ""}` },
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
            { key: "raw", label: "Raw" },
            { key: "adj", label: "Adjusted" },
          ]}
        />
        <span className="ui-meta">Vertical lines: red = split, gray = dividend</span>
      </div>
      <ChartFrame title="Close (last 250 trading days)" size="lg">
        <LineChart data={data}>
          <CartesianGrid stroke={t.border} strokeDasharray="3 3" vertical={false} />
          <XAxis dataKey="x" tick={{ fill: t.muted, fontSize: 11 }} stroke={t.border} minTickGap={24} />
          <YAxis tick={{ fill: t.muted, fontSize: 11 }} stroke={t.border} width={52} domain={["auto", "auto"]} />
          <Tooltip contentStyle={{ background: t.panel, border: `1px solid ${t.border}`, fontSize: 12 }} formatter={(v) => num(v as number)} />
          {s.splits
            .filter((x) => x.date >= first)
            .map((x) => (
              <ReferenceLine key={x.date} x={x.date} stroke={t.down} label={{ value: `Split ${x.ratio}`, fill: t.down, fontSize: 11 }} />
            ))}
          {s.dividends
            .filter((x) => x.ex_date >= first)
            .map((x) => (
              <ReferenceLine key={x.ex_date} x={x.ex_date} stroke={t.muted2} strokeDasharray="2 3" />
            ))}
          <Line dataKey="v" name={adj === "raw" ? "Raw" : "Adjusted"} stroke={t.accent} dot={false} isAnimationActive={false} />
        </LineChart>
      </ChartFrame>
    </div>
  );
}
