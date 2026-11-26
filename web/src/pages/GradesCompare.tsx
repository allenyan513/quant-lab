/** Comparison of two versions: four key numbers, a cross table (shaded by count, diagonal in bold, with Total), the stocks whose grade changed most, and daily agreement.
 * Versions A, B and the date are on the right of the tab row. */
import { useMemo } from "react";
import { useNavigate, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Compare, Grade, GradeDay } from "../api/types";
import { Lines } from "../charts";
import { fieldStyle, InlineField, Load } from "../components/console";
import { GradeBadge } from "../design/grade-badge";
import { PageHead, PageSection } from "../design/public-chrome";
import { Empty, KpiCell, KpiStrip, Panel, PanelHead, Row, Stack, Td, Th } from "../design/ui";
import { int, num } from "../lib/format";
import { GRADES } from "../lib/grades";
import { useBase, useProductKey } from "../lib/product";
import { GradeTabs } from "./Grades";

const KEYS: (Grade | null)[] = [...GRADES, null];
const pct = (v: number | null) => (v === null ? "—" : `${num(v * 100, 1)}%`);

export default function GradesCompare() {
  const [params] = useSearchParams();
  const nav = useNavigate();
  const a = params.get("a") ?? undefined;
  const b = params.get("b") ?? undefined;
  const date = params.get("date") ?? undefined;
  const product = useProductKey();
  const base = useBase();
  const q = useApi<Compare>(`/grades/compare${qs({ a, b, date, product })}`);
  const c = q.data;
  const dayA = useApi<GradeDay>(c?.date && c.a ? `/grades/${c.date}/${encodeURIComponent(c.a)}${qs({ product })}` : null);
  const dayB = useApi<GradeDay>(c?.date && c.b ? `/grades/${c.date}/${encodeURIComponent(c.b)}${qs({ product })}` : null);
  const set = (k: string, v: string) => {
    const next = Object.fromEntries(params.entries());
    next[k] = v;
    if (k !== "date") delete next.date;
    nav(`${base}/grades/compare${qs(next)}`);
  };
  const tools = c && (
    <>
      {(["a", "b"] as const).map((k) => (
        <InlineField key={k} label={`Version ${k.toUpperCase()}`}>
          <select value={c[k] ?? ""} onChange={(e) => set(k, e.target.value)} style={fieldStyle}>
            {c.models.map((m) => (
              <option key={m}>{m}</option>
            ))}
          </select>
        </InlineField>
      ))}
      <InlineField label="Date">
        <select value={c.date ?? ""} onChange={(e) => set("date", e.target.value)} style={fieldStyle}>
          {[...c.series].reverse().map((s) => (
            <option key={s.as_of}>{s.as_of}</option>
          ))}
        </select>
      </InlineField>
    </>
  );
  return (
    <>
      <PageHead title="Grades" lede="How much two versions differ on the same day" />
      <GradeTabs right={tools} />
      <PageSection pad="bottom">
        <Load q={q}>
          {(c) =>
            !c.series.length ? (
              <Panel flush>
                <Empty>{c.a && c.b && c.a !== c.b ? `${c.a} and ${c.b} have no day where both published grades.` : "Pick two different versions."}</Empty>
              </Panel>
            ) : (
              <Body c={c} A={dayA.data} B={dayB.data} />
            )
          }
        </Load>
      </PageSection>
    </>
  );
}

type Mover = { t: string; name: string | null; a: Grade; b: Grade; steps: number };

function Body({ c, A, B }: { c: Compare; A?: GradeDay; B?: GradeDay }) {
  // stocks whose grade changed most: the frontend computes it from both sides' grades that day (needs company names). The four key numbers use the backend summary, same definition as the command line.
  const movers = useMemo(() => {
    if (!A || !B) return null;
    const gb = new Map(B.rows.map((r) => [r.ticker, r]));
    const out: Mover[] = [];
    for (const ra of A.rows) {
      const rb = gb.get(ra.ticker);
      if (!rb || !ra.grade || !rb.grade) continue;
      const d = GRADES.indexOf(ra.grade) - GRADES.indexOf(rb.grade); // positive = a better grade in B
      if (d !== 0) out.push({ t: ra.ticker, name: rb.name ?? ra.name ?? null, a: ra.grade, b: rb.grade, steps: d });
    }
    return {
      up: out.filter((m) => m.steps > 0).sort((x, y) => y.steps - x.steps || x.t.localeCompare(y.t)),
      down: out.filter((m) => m.steps < 0).sort((x, y) => x.steps - y.steps || x.t.localeCompare(y.t)),
    };
  }, [A, B]);
  const s = c.summary;
  const low = (v: number | null | undefined, min: number) => (v != null && v < min ? "var(--warn)" : undefined);
  return (
    <div className="cx-stack">
      <KpiStrip columns={4}>
        <KpiCell
          label="Universe overlap"
          value={<span style={{ color: low(s?.overlap, 0.85) }}>{pct(s?.overlap ?? null)}</span>}
          sub={s ? `Expected ≥ 85% · in both ${int(s.both)} ÷ smaller side ${int(Math.min(s.a, s.b))}` : "Expected ≥ 85%"}
          size="lg"
        />
        <KpiCell label="Same grade" value={<span style={{ color: low(s?.same_grade, 0.5) }}>{pct(s?.same_grade ?? null)}</span>} sub={s ? `Expected ≥ 50% · graded on both sides: ${int(s.graded)}` : "Expected ≥ 50%"} size="lg" />
        <KpiCell label="Within one grade" value={pct(s?.within_one ?? null)} sub="Expected —" size="lg" />
        <KpiCell label="Rank correlation" value={<span style={{ color: low(s?.rank_corr, 0.7) }}>{s?.rank_corr == null ? "—" : num(s.rank_corr, 2)}</span>} sub="Expected ≥ 0.7" size="lg" />
      </KpiStrip>
      <div className="cx-workbench grid-main-aside">
        <div className="cx-main">
          <Crosstab c={c} />
        </div>
        <div className="cx-aside cx-stack">
          <Movers title={`Most upgraded in ${c.b}`} count={movers?.up.length} rows={movers?.up.slice(0, 10)} />
          <Movers title={`Most downgraded in ${c.b}`} count={movers?.down.length} rows={movers?.down.slice(0, 10)} />
        </div>
      </div>
      {c.series.length < 2 ? (
        <Panel flush>
          <PanelHead title="Daily agreement" />
          <Empty>Need at least two days to draw a trend ({c.a} and {c.b} have both published on only {c.series.length} day(s) so far).</Empty>
        </Panel>
      ) : (
        <Lines
          title="Daily agreement"
          note={`${c.a} vs ${c.b}; stocks graded on both sides`}
          data={c.series.map((x) => ({ x: x.as_of, same: x.same_grade === null ? null : x.same_grade * 100, corr: x.rank_corr === null ? null : x.rank_corr * 100 }))}
          lines={[
            { key: "same", name: "Same grade %" },
            { key: "corr", name: "Rank correlation ×100" },
          ]}
        />
      )}
    </div>
  );
}

function Movers({ title, count, rows }: { title: string; count?: number; rows?: Mover[] }) {
  const base = useBase();
  return (
    <Panel flush>
      <PanelHead title={title} note={count !== undefined ? `${int(count)} stocks` : undefined} as="h3" />
      {!rows ? (
        <Empty>Loading grades for both sides…</Empty>
      ) : !rows.length ? (
        <Empty>None.</Empty>
      ) : (
        rows.map((m) => (
          <Row key={m.t} href={`${base}/tickers/${m.t}`} height={44}>
            <Stack grow primary={<span className="num">{m.t}</span>} secondary={m.name ?? undefined} />
            <span className="cx-inline">
              <GradeBadge grades={[m.a]} ticker={m.t} />→<GradeBadge grades={[m.b]} ticker={m.t} />
            </span>
          </Row>
        ))
      )}
    </Panel>
  );
}

function Crosstab({ c }: { c: Compare }) {
  const n = (x: Grade | null, y: Grade | null) => c.crosstab.find((r) => r.grade_a === x && r.grade_b === y)?.n ?? 0;
  const max = Math.max(1, ...c.crosstab.map((r) => r.n));
  const rowSum = (x: Grade | null) => KEYS.reduce((s, y) => s + n(x, y), 0);
  const colSum = (y: Grade | null) => KEYS.reduce((s, x) => s + n(x, y), 0);
  const total = c.crosstab.reduce((s, r) => s + r.n, 0);
  return (
    <Panel flush>
      <PanelHead title={`Crosstab for ${c.date}`} note={`Rows are ${c.a}, columns are ${c.b}; darker cells mean more stocks`} />
      <div className="x-scroll">
        <table className="cx-xtab">
          <thead>
            <tr>
              <Th>
                {c.a} \ {c.b}
              </Th>
              {KEYS.map((k) => (
                <Th key={String(k)} align="right">
                  <GradeBadge grades={[k]} ticker={c.b ?? ""} />
                </Th>
              ))}
              <Th align="right" className="cx-total">
                Total
              </Th>
            </tr>
          </thead>
          <tbody>
            {KEYS.map((x) => (
              <tr key={String(x)}>
                <Td>
                  <GradeBadge grades={[x]} ticker={c.a ?? ""} />
                </Td>
                {KEYS.map((y) => {
                  const v = n(x, y);
                  const diag = x === y && x !== null;
                  return (
                    <Td
                      key={String(y)}
                      num
                      className={diag ? "cx-heat cx-diag" : "cx-heat"}
                      style={v ? { background: `color-mix(in srgb, var(--accent) ${Math.round((v / max) * 30)}%, transparent)` } : undefined}
                    >
                      {v ? int(v) : ""}
                    </Td>
                  );
                })}
                <Td num className="cx-total">
                  {int(rowSum(x))}
                </Td>
              </tr>
            ))}
            <tr>
              <Td className="cx-total">Total</Td>
              {KEYS.map((y) => (
                <Td key={String(y)} num className="cx-total">
                  {int(colSum(y))}
                </Td>
              ))}
              <Td num className="cx-total">
                {int(total)}
              </Td>
            </tr>
          </tbody>
        </table>
      </div>
    </Panel>
  );
}


