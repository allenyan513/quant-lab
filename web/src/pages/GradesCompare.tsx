/** 两个模型的对比：四个关键数，交叉表（按数量深浅着色，对角线加粗，带合计），换档最多的股票，每天的一致程度。
 *  模型 A、B 和日期在分页那一行的右边。 */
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
import { GradeTabs } from "./Grades";

const KEYS: (Grade | null)[] = [...GRADES, null];
const pct = (v: number | null) => (v === null ? "—" : `${num(v * 100, 1)}%`);

export default function GradesCompare() {
  const [params] = useSearchParams();
  const nav = useNavigate();
  const a = params.get("a") ?? undefined;
  const b = params.get("b") ?? undefined;
  const date = params.get("date") ?? undefined;
  const q = useApi<Compare>(`/grades/compare${qs({ a, b, date })}`);
  const c = q.data;
  const dayA = useApi<GradeDay>(c?.date && c.a ? `/grades/${c.date}/${encodeURIComponent(c.a)}` : null);
  const dayB = useApi<GradeDay>(c?.date && c.b ? `/grades/${c.date}/${encodeURIComponent(c.b)}` : null);
  const set = (k: string, v: string) => {
    const next = Object.fromEntries(params.entries());
    next[k] = v;
    if (k !== "date") delete next.date;
    nav(`/grades/compare${qs(next)}`);
  };
  const tools = c && (
    <>
      {(["a", "b"] as const).map((k) => (
        <InlineField key={k} label={`模型 ${k.toUpperCase()}`}>
          <select value={c[k] ?? ""} onChange={(e) => set(k, e.target.value)} style={fieldStyle}>
            {c.models.map((m) => (
              <option key={m}>{m}</option>
            ))}
          </select>
        </InlineField>
      ))}
      <InlineField label="日期">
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
      <PageHead title="评级" lede="两个模型在同一天的评级差多少" />
      <GradeTabs right={tools} />
      <PageSection pad="bottom">
        <Load q={q}>
          {(c) =>
            !c.series.length ? (
              <Panel flush>
                <Empty>{c.a && c.b && c.a !== c.b ? `${c.a} 和 ${c.b} 没有同一天都发布过的评级。` : "选两个不同的模型。"}</Empty>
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
  const stats = useMemo(() => {
    if (!A || !B) return null;
    const ga = new Map(A.rows.map((r) => [r.ticker, r]));
    const gb = new Map(B.rows.map((r) => [r.ticker, r]));
    const union = new Set([...ga.keys(), ...gb.keys()]);
    let both = 0;
    let graded = 0;
    let same = 0;
    let near = 0;
    const movers: Mover[] = [];
    for (const [t, ra] of ga) {
      const rb = gb.get(t);
      if (!rb) continue;
      both++;
      if (!ra.grade || !rb.grade) continue;
      graded++;
      const d = GRADES.indexOf(ra.grade) - GRADES.indexOf(rb.grade); // 正 = 在 B 里档位更好
      if (d === 0) same++;
      if (Math.abs(d) <= 1) near++;
      if (d !== 0) movers.push({ t, name: rb.name ?? ra.name ?? null, a: ra.grade, b: rb.grade, steps: d });
    }
    return {
      overlap: union.size ? both / union.size : null,
      same: graded ? same / graded : null,
      near: graded ? near / graded : null,
      up: [...movers].filter((m) => m.steps > 0).sort((x, y) => y.steps - x.steps || x.t.localeCompare(y.t)).slice(0, 10),
      down: [...movers].filter((m) => m.steps < 0).sort((x, y) => x.steps - y.steps || x.t.localeCompare(y.t)).slice(0, 10),
      upCount: movers.filter((m) => m.steps > 0).length,
      downCount: movers.filter((m) => m.steps < 0).length,
    };
  }, [A, B]);
  const corr = c.series.find((s) => s.as_of === c.date)?.rank_corr ?? null;
  const low = (v: number | null, min: number) => (v !== null && v < min ? "var(--warn)" : undefined);
  return (
    <div className="cx-stack">
      <KpiStrip columns={4}>
        <KpiCell label="股票池重合度" value={<span style={{ color: low(stats?.overlap ?? null, 0.85) }}>{pct(stats?.overlap ?? null)}</span>} sub="预期 ≥ 85%" size="lg" />
        <KpiCell label="同档" value={<span style={{ color: low(stats?.same ?? null, 0.5) }}>{pct(stats?.same ?? null)}</span>} sub="预期 ≥ 50%" size="lg" />
        <KpiCell label="差一档以内" value={pct(stats?.near ?? null)} sub="预期 —" size="lg" />
        <KpiCell label="名次相关" value={<span style={{ color: low(corr, 0.7) }}>{corr === null ? "—" : num(corr, 2)}</span>} sub="预期 ≥ 0.7" size="lg" />
      </KpiStrip>
      <div className="cx-workbench grid-main-aside">
        <div className="cx-main">
          <Crosstab c={c} />
        </div>
        <div className="cx-aside cx-stack">
          <Movers title={`在 ${c.b} 里升档最多`} count={stats?.upCount} rows={stats?.up} />
          <Movers title={`在 ${c.b} 里降档最多`} count={stats?.downCount} rows={stats?.down} />
        </div>
      </div>
      {c.series.length < 2 ? (
        <Panel flush>
          <PanelHead title="每天的一致程度" />
          <Empty>至少要两天才画得出走势（{c.a} 和 {c.b} 现在只有 {c.series.length} 天都发布过）。</Empty>
        </Panel>
      ) : (
        <Lines
          title="每天的一致程度"
          note={`${c.a} 对 ${c.b}；两边都评上级的股票`}
          data={c.series.map((s) => ({ x: s.as_of, same: s.same_grade === null ? null : s.same_grade * 100, corr: s.rank_corr === null ? null : s.rank_corr * 100 }))}
          lines={[
            { key: "same", name: "同档比例 %" },
            { key: "corr", name: "名次相关 ×100" },
          ]}
        />
      )}
    </div>
  );
}

function Movers({ title, count, rows }: { title: string; count?: number; rows?: Mover[] }) {
  return (
    <Panel flush>
      <PanelHead title={title} note={count !== undefined ? `${int(count)} 只` : undefined} as="h3" />
      {!rows ? (
        <Empty>正在取两边的评级…</Empty>
      ) : !rows.length ? (
        <Empty>没有。</Empty>
      ) : (
        rows.map((m) => (
          <Row key={m.t} href={`/tickers/${m.t}`} height={44}>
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
      <PanelHead title={`${c.date} 的交叉表`} note={`行是 ${c.a}，列是 ${c.b}；格子越深，股票越多`} />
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
                合计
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
              <Td className="cx-total">合计</Td>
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


