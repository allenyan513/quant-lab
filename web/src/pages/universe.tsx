import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { api } from "@/api";
import { PageHead, Waiting } from "@/components/page";
import { Panel, PanelFoot, PanelHead, Pill, Segmented, Td, Th } from "@/design/ui";
import { cap, fixed, int, pct, tone } from "@/lib/format";
import { useApi } from "@/lib/use-api";

const SIZES = [
  { key: "1e10", label: "100 亿以上" },
  { key: "1e9", label: "10 亿以上" },
  { key: "0", label: "全部" },
] as const;
type Size = (typeof SIZES)[number]["key"];

/** 股票池: who was eligible at one month end (GET /api/universe). */
export function UniversePage() {
  const [params, setParams] = useSearchParams();
  const month = params.get("month") ?? undefined;
  const size = (params.get("min") ?? "1e10") as Size;
  const [filter, setFilter] = useState("");
  const { data: u, error } = useApi(() => api.universe(month, Number(size)), [month, size]);
  const set = (k: string, v: string) => setParams((p) => (p.set(k, v), p), { replace: true });
  if (!u) return <Waiting title="股票池" error={error} />;
  const f = filter.trim().toUpperCase();
  const shown = f ? u.companies.filter((c) => c.ticker.toUpperCase().startsWith(f) || (c.name ?? "").toUpperCase().includes(f) || (c.sector ?? "").toUpperCase().includes(f)) : u.companies;
  const sectors = new Map<string, number>();
  for (const c of u.companies) sectors.set(c.sector ?? "—", (sectors.get(c.sector ?? "—") ?? 0) + 1);
  return (
    <>
      <PageHead title="股票池" sub={<>每个月底 qf 的 eligible 公司（时点正确：只用当时已知的数据）；SUE 是 120 天内最近一次财报的</>} />
      <Panel flush>
        <PanelHead title={<><span className="num">{u.month}</span> · <span className="num">{int(u.count)}</span> 家</>}>
          <select className="lab-select num" value={u.month} onChange={(e) => set("month", e.target.value)} aria-label="月份">
            {[...u.months].reverse().map((m) => (
              <option key={m}>{m}</option>
            ))}
          </select>
          <Segmented options={SIZES} value={size} onChange={(v) => set("min", v)} />
          <input className="lab-input" placeholder="代码 / 名字 / 行业" value={filter} onChange={(e) => setFilter(e.target.value)} />
        </PanelHead>
        <div className="lab-chips">
          {[...sectors.entries()].sort((a, b) => b[1] - a[1]).map(([s, n]) => (
            <button key={s} type="button" className="chip" aria-pressed={filter === s.toUpperCase()} onClick={() => setFilter(filter === s.toUpperCase() ? "" : s.toUpperCase())}>
              {s} <span className="num">{n}</span>
            </button>
          ))}
        </div>
        <table>
          <thead>
            <tr>
              <Th>代码</Th>
              <Th>公司</Th>
              <Th>行业</Th>
              <Th align="right">市值</Th>
              <Th align="right">当月收益</Th>
              <Th align="right">SUE</Th>
              <Th>市值判定</Th>
            </tr>
          </thead>
          <tbody>
            {shown.map((c) => (
              <tr key={c.sid}>
                <Td num align="left">
                  <Link className="c-accent" to={`/companies/${c.sid}`}>
                    {c.ticker}
                  </Link>
                </Td>
                <Td>{c.name}</Td>
                <Td>{c.sector}</Td>
                <Td num>{c.mcap == null ? "—" : cap(c.mcap)}</Td>
                <Td num className={tone(c.ret)}>{pct(c.ret)}</Td>
                <Td num className={tone(c.sue)}>{fixed(c.sue, 3, true)}</Td>
                <Td>{c.verdict && <Pill tone={c.verdict === "wrong" ? "down" : "muted"}>{c.verdict}</Pill>}</Td>
              </tr>
            ))}
          </tbody>
        </table>
        <PanelFoot>
          <span className="ui-meta">
            显示 <span className="num">{int(shown.length)}</span> / <span className="num">{int(u.count)}</span>；判为 wrong 的公司已经不在 eligible 里（qf/data/cap_reviews.csv）
          </span>
        </PanelFoot>
      </Panel>
    </>
  );
}
