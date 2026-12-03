/** Charts: main metric by month, share beating SPY per ruler bucket, yearly bars, generic line.
 * Wrapped in Terminal's Panel + PanelHead. Colors come only from Terminal tokens (SVG attributes drawn by Recharts cannot read CSS variables,
 * so they are read first with getComputedStyle): line colors are --series-1...5 (they only say "which line", not good or bad),
 * good/bad is --up / --down, and the ruler's five buckets (S...D) are GRADE_LINE in lib/status.ts. */
import { useMemo, type ReactElement, type ReactNode } from "react";
import {
  Bar,
  CartesianGrid,
  Cell,
  ComposedChart,
  Legend,
  Line,
  LineChart,
  ReferenceLine,
  ResponsiveContainer,
  Tooltip,
  XAxis,
  YAxis,
} from "recharts";
import type { Evaluation } from "../api/types";
import { cx, Panel, PanelHead } from "../design/ui";
import { num } from "../lib/format";
import { GRADES, GRADE_LINE } from "../lib/status";

const SERIES_TOKENS = ["--series-1", "--series-3", "--series-4", "--series-5", "--series-2", "--muted"];

/** Read the value of a token (light only, reading once is enough). */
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

/** Main metric by month (bars: positive blue, negative orange-red) plus a 12-period moving average (line). */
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

/** Share of each of the five grades beating SPY (five lines); the dashed line is the whole stock universe. */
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

/** Generic line chart: each row of data has x and several columns. marks: dashed vertical lines at these x values (e.g. a new paper segment). */
export function Lines({
  title,
  note,
  size,
  ...plot
}: {
  title: ReactNode;
  note?: ReactNode;
  size?: "sm" | "lg";
} & LinePlotProps) {
  return (
    <ChartFrame title={title} note={note} size={size}>
      {linePlot(plot)}
    </ChartFrame>
  );
}

type LinePlotProps = {
  data: Record<string, unknown>[];
  lines: { key: string; name: string; dashed?: boolean }[];
  yFormat?: (v: number) => string;
  zero?: boolean;
  marks?: { x: string; label?: string }[];
  legend?: boolean;
  /** false: no x axis (a plot whose x axis is the one drawn below it) */
  xAxis?: boolean;
};

/** The plot alone, for a panel that holds more than one chart (components/results.tsx: equity with its drawdown below). Give it a box with
 * a height (.cx-chart). */
export function LinePlot({ className, ...plot }: LinePlotProps & { className?: string }) {
  return (
    <div className={cx("cx-chart", className)}>
      <ResponsiveContainer width="100%" height="100%">
        {linePlot(plot)}
      </ResponsiveContainer>
    </div>
  );
}

function linePlot({ data, lines, yFormat, zero, marks, legend: showLegend, xAxis }: LinePlotProps) {
  return <LinePlotChart data={data} lines={lines} yFormat={yFormat} zero={zero} marks={marks} legend={showLegend} xAxis={xAxis} />;
}

function LinePlotChart({ data, lines, yFormat, zero, marks, legend: showLegend, xAxis, ...rest }: LinePlotProps) {
  const t = useTokens();
  return (
    <LineChart data={data} {...rest}>
      {axes(t, yFormat).map((a) => (a.key === "x" && xAxis === false ? <XAxis key="x" dataKey="x" hide /> : a))}
      {(showLegend ?? lines.length > 1) && legend}
      {zero && <ReferenceLine y={0} stroke={t.muted} />}
      {marks?.map((m) => (
        <ReferenceLine key={m.x} x={m.x} stroke={t.muted} strokeDasharray="5 4" label={m.label ? { value: m.label, position: "insideTopLeft", fill: t.muted, fontSize: 11 } : undefined} />
      ))}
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
  );
}
