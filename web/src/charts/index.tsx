/** 图表：主指标按月、各档跑赢比例、分年度柱状、评级历史、通用折线。
 *  外面是 Terminal 的 Panel + PanelHead。颜色只从 Terminal 的 token 里取（Recharts 画的 SVG 属性读不到 CSS 变量，
 *  所以先用 getComputedStyle 读出来）：线的颜色是 --series-1…5（只表示"哪一条"，不表示好坏），
 *  好坏是 --up / --down，五档见 lib/grades.ts 的 GRADE_LINE。 */
import { useMemo, type ReactElement, type ReactNode } from "react";
import {
  Bar,
  CartesianGrid,
  Cell,
  ComposedChart,
  Legend,
  Line,
  LineChart,
  ReferenceArea,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { Evaluation, Grade, ScorePoint, TickerHistory } from "../api/types";
import { cx, Panel, PanelHead } from "../design/ui";
import { num } from "../lib/format";
import { GRADES, GRADE_LINE } from "../lib/grades";

const SERIES_TOKENS = ["--series-1", "--series-3", "--series-4", "--series-5", "--series-2", "--muted"];

/** 读 token 的值（只有浅色，读一次就够）。 */
export function token(name: string): string {
  return getComputedStyle(document.documentElement).getPropertyValue(name).trim();
}

export function useTokens() {
  return useMemo(
    () => ({
      text: token("--text"),
      muted: token("--muted"),
      muted2: token("--muted-2"),
      border: token("--border"),
      panel: token("--panel"),
      accent: token("--accent"),
      up: token("--up"),
      down: token("--down"),
      series: SERIES_TOKENS.map(token),
    }),
    [],
  );
}

type T = ReturnType<typeof useTokens>;

function axes(t: T, yFormat?: (v: number) => string, domain: [number | string, number | string] = ["auto", "auto"]) {
  const tick = { fill: t.muted, fontSize: 11, fontFamily: "var(--font-mono)" };
  return [
    <CartesianGrid key="g" stroke={t.border} strokeDasharray="3 3" vertical={false} />,
    <XAxis key="x" dataKey="x" tick={tick} stroke={t.border} minTickGap={24} />,
    <YAxis key="y" tick={tick} stroke={t.border} width={52} tickFormatter={yFormat} domain={domain} ticks={domain[0] === 0 && domain[1] === 100 ? [0, 10, 30, 50, 70, 90, 100] : undefined} />,
    <Tooltip
      key="t"
      contentStyle={{ background: t.panel, border: `1px solid ${t.border}`, borderRadius: 6, fontSize: 12 }}
      labelStyle={{ color: t.text }}
      formatter={(v) => (typeof v === "number" ? num(v, 2) : String(v))}
    />,
  ];
}

const legend = <Legend wrapperStyle={{ fontSize: 12 }} />;

export function ChartFrame({ title, note, children, size }: { title: ReactNode; note?: ReactNode; children: ReactNode; size?: "sm" | "lg" }) {
  return (
    <Panel flush>
      <PanelHead title={title} note={note} />
      <div className={cx("cx-chart", size && `cx-chart-${size}`)}>
        <ResponsiveContainer width="100%" height="100%">
          {children as ReactElement}
        </ResponsiveContainer>
      </div>
    </Panel>
  );
}

/** 主指标按月（柱：正的蓝、负的橙红）加 12 期移动平均（线）。 */
export function MonthlyMain({ ev }: { ev: Evaluation }) {
  const t = useTokens();
  const data = ev.monthly.map((m, i, all) => {
    const win = all.slice(Math.max(0, i - 11), i + 1).map((r) => r.main).filter((v): v is number => v !== null);
    return { x: m.date.slice(0, 7), main: m.main, ma: i >= 11 && win.length ? win.reduce((a, b) => a + b, 0) / win.length : null };
  });
  return (
    <ChartFrame title="Main metric by month" note="Share of S beating SPY minus share of all, pp; the line is a 12-period moving average">
      <ComposedChart data={data}>
        {axes(t)}
        <ReferenceLine y={0} stroke={t.muted} />
        <Bar dataKey="main" name="Main metric" isAnimationActive={false}>
          {data.map((d, i) => (
            <Cell key={i} fill={(d.main ?? 0) >= 0 ? t.accent : t.down} />
          ))}
        </Bar>
        <Line dataKey="ma" name="12-period avg" stroke={t.text} dot={false} strokeWidth={2} isAnimationActive={false} connectNulls />
      </ComposedChart>
    </ChartFrame>
  );
}

/** 五档各自跑赢 SPY 的比例（五条线），虚线是股票池整体。 */
export function GradeLines({ ev }: { ev: Evaluation }) {
  const t = useTokens();
  const data = ev.monthly.map((m) => ({ x: m.date.slice(0, 7), ...Object.fromEntries(GRADES.map((g) => [g, m[g]])), base: m.base }));
  return (
    <ChartFrame title="Share beating SPY by grade" note="%; the grey dashed line is the whole universe">
      <LineChart data={data}>
        {axes(t)}
        {legend}
        {GRADES.map((g) => (
          <Line
            key={g}
            dataKey={g}
            name={g}
            stroke={token(GRADE_LINE[g].token)}
            strokeDasharray={GRADE_LINE[g].dashed ? "5 3" : undefined}
            dot={false}
            strokeWidth={1.6}
            isAnimationActive={false}
          />
        ))}
        <Line dataKey="base" name="All" stroke={t.muted2} strokeDasharray="2 3" dot={false} isAnimationActive={false} />
      </LineChart>
    </ChartFrame>
  );
}

export function YearlyBars({ ev }: { ev: Evaluation }) {
  const t = useTokens();
  const data = ev.yearly.map((y) => ({ x: String(y.year), main: y.main, s_d: y.s_d }));
  return (
    <ChartFrame title="By year" note="Main metric and S minus D, pp">
      <ComposedChart data={data}>
        {axes(t)}
        {legend}
        <ReferenceLine y={0} stroke={t.muted} />
        <Bar dataKey="main" name="Main metric" fill={t.series[0]} isAnimationActive={false} />
        <Bar dataKey="s_d" name="S minus D" fill={t.series[1]} isAnimationActive={false} />
      </ComposedChart>
    </ChartFrame>
  );
}

/** 版本的成绩：累计 Rank IC。训练见过的日子（不算数）是灰色虚线，之后是实线；一直往上走 = 一直有效。 */
export function CumulativeIC({ points, note }: { points: ScorePoint[]; note?: ReactNode }) {
  const t = useTokens();
  const lastIn = points.reduce((k, p, i) => (p.in_sample ? i : k), -1);
  const data = points.map((p, i) => ({
    x: p.as_of,
    seen: i <= lastIn ? p.cum : null,
    counted: i >= lastIn ? p.cum : null, // 接上灰线的最后一点，两段连起来
  }));
  return (
    <ChartFrame title="Cumulative Rank IC" note={note ?? "Rising = still working; flat = stopped working"}>
      <LineChart data={data}>
        {axes(t, (v) => num(v, 1))}
        <ReferenceLine y={0} stroke={t.muted} />
        {lastIn >= 0 && <Line dataKey="seen" name="Seen in training (not counted)" stroke={t.muted2} strokeDasharray="5 4" dot={false} strokeWidth={1.6} isAnimationActive={false} />}
        <Line dataKey="counted" name="Counted" stroke={t.accent} dot={false} strokeWidth={2} isAnimationActive={false} />
      </LineChart>
    </ChartFrame>
  );
}

/** 版本的成绩：各档的平均收益（%）。从 S 到 D 一档比一档低 = 分档有效；虚线是全部评上级的平均。 */
export function GradeReturns({ grades, note }: { grades: Record<string, number | null>; note?: ReactNode }) {
  const t = useTokens();
  const data = GRADES.map((g) => ({ x: g, v: grades[g] === null || grades[g] === undefined ? null : (grades[g] as number) * 100 }));
  const all = grades.all;
  return (
    <ChartFrame title="Average return by grade" note={note ?? "%; falling from S to D = the grades work"}>
      <ComposedChart data={data}>
        {axes(t, (v) => num(v, 1))}
        <ReferenceLine y={0} stroke={t.muted} />
        {all !== null && all !== undefined && <ReferenceLine y={all * 100} stroke={t.muted2} strokeDasharray="2 3" />}
        <Bar dataKey="v" name="Avg return %" isAnimationActive={false} maxBarSize={28}>
          {data.map((d) => (
            <Cell key={d.x} fill={token(GRADE_LINE[d.x as Grade].token)} />
          ))}
        </Bar>
      </ComposedChart>
    </ChartFrame>
  );
}

/** 通用折线：data 的每行有 x 和若干列。 */
export function Lines({
  title,
  note,
  data,
  lines,
  yFormat,
  size,
  zero,
}: {
  title: ReactNode;
  note?: ReactNode;
  data: Record<string, unknown>[];
  lines: { key: string; name: string; dashed?: boolean }[];
  yFormat?: (v: number) => string;
  size?: "sm" | "lg";
  zero?: boolean;
}) {
  const t = useTokens();
  return (
    <ChartFrame title={title} note={note} size={size}>
      <LineChart data={data}>
        {axes(t, yFormat)}
        {lines.length > 1 && legend}
        {zero && <ReferenceLine y={0} stroke={t.muted} />}
        {lines.map((l, i) => (
          <Line
            key={l.key}
            dataKey={l.key}
            name={l.name}
            stroke={t.series[i % t.series.length]}
            strokeDasharray={l.dashed ? "4 3" : undefined}
            dot={false}
            strokeWidth={1.6}
            isAnimationActive={false}
            connectNulls
          />
        ))}
      </LineChart>
    </ChartFrame>
  );
}

/** 百分位的分档线（10/30/70/90）和每一档的淡色带：S、A 绿，C、D 橙红，越靠两头越深。 */
const BANDS: { y1: number; y2: number; token: string; opacity: number }[] = [
  { y1: 90, y2: 100, token: "--up", opacity: 0.1 },
  { y1: 70, y2: 90, token: "--up", opacity: 0.05 },
  { y1: 10, y2: 30, token: "--down", opacity: 0.05 },
  { y1: 0, y2: 10, token: "--down", opacity: 0.1 },
];

/** 一只股票的评级历史：名次百分位的线，点的颜色是当天的档位（Terminal 的档位配色）；多个版本叠在一起。
 *  y 轴固定 0–100，背景是分档的淡色带。 */
export function TickerChart({ h, models }: { h: TickerHistory; models: string[] }) {
  const t = useTokens();
  const byDay = new Map<string, Record<string, unknown>>();
  for (const r of [...h.rows].reverse()) {
    if (!models.includes(r.model_version)) continue;
    const row = byDay.get(r.as_of) ?? { x: r.as_of };
    row[r.model_version] = r.percentile;
    row[`${r.model_version}_g`] = r.grade;
    byDay.set(r.as_of, row);
  }
  const data = [...byDay.values()];
  // 天数多时每天一个点会连成一片，盖住线的颜色（两个版本都是 S、A 时两条线都成了绿的，分不清）：只在点少时画
  const dots = data.length <= 60;
  const dot = (model: string) =>
    function GradeDot(props: { cx?: number; cy?: number; payload?: Record<string, unknown> }) {
      const { cx: x, cy: y, payload } = props;
      if (x === undefined || y === undefined || !payload || payload[model] == null) return <g />;
      const g = payload[`${model}_g`] as Grade | null;
      return <circle cx={x} cy={y} r={3} fill={g ? token(GRADE_LINE[g].token) : t.muted2} stroke="none" />;
    };
  return (
    <ChartFrame
      title="Rank percentile"
      note={dots ? "Higher is better; background lines are the grade cutoffs 10 / 30 / 70 / 90, dot color is that day's grade" : "Higher is better; background lines are the grade cutoffs 10 / 30 / 70 / 90, one color per version"}
      size="lg"
    >
      <LineChart data={data}>
        {BANDS.map((b) => (
          <ReferenceArea key={b.y1} y1={b.y1} y2={b.y2} fill={token(b.token)} fillOpacity={b.opacity} stroke="none" ifOverflow="hidden" />
        ))}
        {axes(t, (v) => `${v}`, [0, 100])}
        {legend}
        {models.map((m, i) => (
          <Line key={m} dataKey={m} name={m} stroke={t.series[i % t.series.length]} strokeWidth={dots ? 1.2 : 1.8} dot={dots ? dot(m) : false} isAnimationActive={false} connectNulls />
        ))}
      </LineChart>
    </ChartFrame>
  );
}
