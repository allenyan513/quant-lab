/** One stock: Terminal's EntityHead (ticker, company, industry, grade and rank of the current version), ticker input and version switch in the toolbar,
 * a percentile chart (y axis 0-100, light bands per grade), and a detail table in reverse date order. */
import { useEffect, useMemo, useState, type FormEvent } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Models, TickerHistory } from "../api/types";
import { TickerChart } from "../charts";
import { DataTable, fieldStyle, Load, Tools } from "../components/console";
import { GradeBadge } from "../design/grade-badge";
import { Breadcrumbs, EntityHead, HeadFigure, PageHead, PageSection, TabStrip } from "../design/public-chrome";
import { Chip, Empty, Panel } from "../design/ui";
import { int, money, num } from "../lib/format";
import { GRADES, REASONS, ROLE_NAME } from "../lib/grades";
import { useBase, useProductKey } from "../lib/product";
import { GradeTabs } from "./Grades";

const tabs = (base: string) => [
  { key: "day", href: `${base}/grades`, label: "One day", on: false },
  { key: "compare", href: `${base}/grades/compare`, label: "Compare versions", on: false },
  { key: "ticker", href: `${base}/tickers`, label: "One stock", on: true },
];

export default function Ticker() {
  const { ticker } = useParams();
  const q = useApi<TickerHistory>(ticker ? `/tickers/${encodeURIComponent(ticker)}` : null);
  const models = useApi<Models>(`/models${qs({ product: useProductKey() })}`);
  if (!ticker) {
    return (
      <>
        <PageHead title="Grades" lede="One stock's grade history under each version" />
        <GradeTabs right={<CodeInput />} />
        <PageSection pad="bottom">
          <Panel flush>
            <Empty>Enter a symbol and press Enter.</Empty>
          </Panel>
        </PageSection>
      </>
    );
  }
  return (
    <Load q={q} what="grade history">
      {(h) => <Detail h={h} roles={models.data} />}
    </Load>
  );
}

function CodeInput({ initial = "" }: { initial?: string }) {
  const base = useBase();
  const nav = useNavigate();
  const [text, setText] = useState(initial);
  useEffect(() => setText(initial), [initial]);
  const submit = (e: FormEvent) => {
    e.preventDefault();
    if (text.trim()) nav(`${base}/tickers/${encodeURIComponent(text.trim().toUpperCase())}`);
  };
  return (
    <form onSubmit={submit}>
      <input value={text} onChange={(e) => setText(e.target.value)} placeholder="Symbol, Enter" aria-label="Symbol" style={{ ...fieldStyle, width: 140 }} />
    </form>
  );
}

function Detail({ h, roles }: { h: TickerHistory; roles?: Models }) {
  const base = useBase();
  const role = useMemo(() => new Map((roles?.models ?? []).map((m) => [m.model_version, m.role])), [roles]);
  const real = h.models.filter((m) => !m.endsWith("-test"));
  const tests = h.models.filter((m) => m.endsWith("-test"));
  const active = real.filter((m) => role.get(m) === "primary");
  const [shown, setShown] = useState<string[]>([]);
  const [showTests, setShowTests] = useState(false);
  useEffect(() => setShown(active.length ? active : real), [h.ticker, roles]); // eslint-disable-line react-hooks/exhaustive-deps
  const toggle = (m: string) => setShown((s) => (s.includes(m) ? s.filter((x) => x !== m) : [...s, m]));
  const primary = real.find((m) => role.get(m) === "primary");
  const latest = h.rows.find((r) => r.model_version === primary) ?? h.rows[0];
  const label = (m: string) => {
    if (m.endsWith("-test")) return `${m} test`;
    const r = role.get(m);
    return r === "primary" ? `${m} ${ROLE_NAME[r]}` : `${m} past version`;
  };
  const rows = h.rows.filter((r) => shown.includes(r.model_version));
  const anyReason = rows.some((r) => r.reason);
  return (
    <>
      <EntityHead
        crumbs={<Breadcrumbs items={[{ href: `${base}/grades`, label: "Grades" }, { href: `${base}/tickers`, label: "One stock" }, { label: h.ticker }]} />}
        title={
          <h1 className="page-title">
            <span className="num">{h.ticker}</span>
            {h.company?.name && <span className="c-text2"> · {h.company.name}</span>}
          </h1>
        }
        meta={
          <>
            {h.company?.sector && <span className="eh-meta-item">{h.company.sector}</span>}
            {h.company?.market_cap != null && <span className="eh-meta-item num">Market cap {money(h.company.market_cap)}</span>}
          </>
        }
        figures={
          latest && (
            <>
              <HeadFigure label={`Grade · ${latest.model_version} · ${latest.as_of}`} value={<GradeBadge grades={[latest.grade]} ticker={h.ticker} size="md" />} />
              <HeadFigure label="Rank" value={int(latest.rank)} sub={`Percentile ${num(latest.percentile, 1)}`} />
            </>
          )
        }
        tabs={<TabStrip items={tabs(base)} />}
      />
      <PageSection pad="bottom">
        <div className="cx-stack">
          <Tools>
            <CodeInput initial={h.ticker} />
            {real.map((m) => (
              <Chip key={m} pressed={shown.includes(m)} onClick={() => toggle(m)}>
                {label(m)}
              </Chip>
            ))}
            {tests.length > 0 && (
              <Chip pressed={showTests} onClick={() => setShowTests((v) => !v)}>
                Show tests
              </Chip>
            )}
            {showTests &&
              tests.map((m) => (
                <Chip key={m} pressed={shown.includes(m)} onClick={() => toggle(m)}>
                  {label(m)}
                </Chip>
              ))}
          </Tools>
          {!h.rows.length ? (
            <Panel flush>
              <Empty>No grades for {h.ticker}.</Empty>
            </Panel>
          ) : (
            <>
              <TickerChart h={h} models={shown} />
              <DataTable
                rows={rows}
                rowKey={(r) => `${r.as_of}|${r.model_version}`}
                sort={{ key: "as_of", desc: true }}
                fit={!anyReason}
                cols={[
                  { key: "as_of", title: "Date", width: 110, render: (r) => <span className="num">{r.as_of}</span> },
                  { key: "model_version", title: "Version", width: 120, render: (r) => label(r.model_version) },
                  { key: "grade", title: "Grade", width: 64, render: (r) => <GradeBadge grades={[r.grade]} ticker={h.ticker} />, sort: (r) => (r.grade ? GRADES.indexOf(r.grade) : null) },
                  { key: "rank", title: "Rank", num: true, width: 80, render: (r) => int(r.rank) },
                  { key: "percentile", title: "Percentile", num: true, width: 80, render: (r) => num(r.percentile, 1) },
                  ...(anyReason
                    ? [{ key: "reason", title: "Why ungraded", render: (r: TickerHistory["rows"][number]) => (r.reason ? REASONS[r.reason] ?? r.reason : ""), color: "var(--muted)" }]
                    : []),
                ]}
              />
            </>
          )}
        </div>
      </PageSection>
    </>
  );
}
