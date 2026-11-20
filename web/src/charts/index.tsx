/** 图表：主指标按月、各档跑赢比例、分年度柱状、评级历史、通用折线。颜色跟着浅色 / 深色走
 *  （SVG 属性读不到 CSS 变量，所以从计算后的样式里取一次，系统切换时重取）。 */
import { useEffect, useState, type ReactNode } from "react";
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
import type { Evaluation, Grade, TickerHistory } from "../api/types";
import { num } from "../lib/format";
import { GRADES, GRADE_COLOR, gradeColor } from "../lib/grades";

export const SERIES = ["#1f5eff", "#0e9384", "#7a5af8", "#c11574", "#b45309", "#475467"];

type Theme = { text: string; muted: string; border: string; accent: string; up: string; down: string; panel: string };

function read(): Theme {
  const s = getComputedStyle(document.documentElement);
  const v = (n: string) => s.getPropertyValue(n).trim();
  return { text: v("--text"), muted: v("--muted"), border: v("--border"), accent: v("--accent"), up: v("--up"), down: v("--down"), panel: v("--panel") };
}

export function useTheme(): Theme {
  const [t, setT] = useState(read);
  useEffect(() => {
    const m = window.matchMedia("(prefers-color-scheme: dark)");
    const on = () => setT(read());
    m.addEventListener("change", on);
    return () => m.removeEventListener("change", on);
  }, []);
  return t;
}

function axes(t: Theme, yFormat?: (v: number) => string) {
  const tick = { fill: t.muted, fontSize: 11 };
  return [
    <CartesianGrid key="g" stroke={t.border} strokeDasharray="3 3" vertical={false} />,
    <XAxis key="x" dataKey="x" tick={tick} stroke={t.border} minTickGap={24} />,
    <YAxis key="y" tick={tick} stroke={t.border} width={52} tickFormatter={yFormat} domain={["auto", "auto"]} />,
    <Tooltip
      key="t"
      contentStyle={{ background: t.panel, border: `1px solid ${t.border}`, borderRadius: 6, fontSize: 12 }}
      labelStyle={{ color: t.text }}
      formatter={(v) => (typeof v === "number" ? num(v, 2) : String(v))}
    />,
  ];
}

export function ChartFrame({ title, note, children, size = "" }: { title: ReactNode; note?: ReactNode; children: ReactNode; size?: "" | "small" | "tall" }) {
  return (
    <div className="panel">
      <div className="panel-head">
        <h2>{title}</h2>
        {note && <span className="meta">{note}</span>}
      </div>
      <div className={`chart ${size}`}>
        <ResponsiveContainer width="100%" height="100%">
          {children as React.ReactElement}
        </ResponsiveContainer>
      </div>
    </div>
  );
}

/** 主指标按月（柱，正蓝负红）加 12 期移动平均（线）。 */
export function MonthlyMain({ ev }: { ev: Evaluation }) {
  const t = useTheme();
  const data = ev.monthly.map((m, i, all) => {
    const win = all.slice(Math.max(0, i - 11), i + 1).map((r) => r.main).filter((v): v is number => v !== null);
    return { x: m.date.slice(0, 7), main: m.main, ma: i >= 11 && win.length ? win.reduce((a, b) => a + b, 0) / win.length : null };
  });
  return (
    <ChartFrame title="主指标按月" note="S 档跑赢 SPY 的比例 − 全部的比例，百分点；线是 12 期移动平均">
      <ComposedChart data={data}>
        {axes(t)}
        <ReferenceLine y={0} stroke={t.muted} />
        <Bar dataKey="main" name="主指标" isAnimationActive={false}>
          {data.map((d, i) => (
            <Cell key={i} fill={(d.main ?? 0) >= 0 ? t.accent : t.down} />
          ))}
        </Bar>
        <Line dataKey="ma" name="12 期平均" stroke={t.text} dot={false} strokeWidth={2} isAnimationActive={false} connectNulls />
      </ComposedChart>
    </ChartFrame>
  );
}

/** 五档各自跑赢 SPY 的比例（五条线），虚线是全部的比例。 */
export function GradeLines({ ev }: { ev: Evaluation }) {
  const t = useTheme();
  const data = ev.monthly.map((m) => ({ x: m.date.slice(0, 7), ...Object.fromEntries(GRADES.map((g) => [g, m[g]])), base: m.base }));
  return (
    <ChartFrame title="各档跑赢 SPY 的比例" note="%；虚线是股票池整体">
      <LineChart data={data}>
        {axes(t)}
        <Legend wrapperStyle={{ fontSize: 12 }} />
        {GRADES.map((g) => (
          <Line key={g} dataKey={g} name={g} stroke={GRADE_COLOR[g]} dot={false} strokeWidth={1.6} isAnimationActive={false} />
        ))}
        <Line dataKey="base" name="全部" stroke={t.muted} strokeDasharray="4 3" dot={false} isAnimationActive={false} />
      </LineChart>
    </ChartFrame>
  );
}

export function YearlyBars({ ev }: { ev: Evaluation }) {
  const t = useTheme();
  const data = ev.yearly.map((y) => ({ x: String(y.year), main: y.main, s_d: y.s_d }));
  return (
    <ChartFrame title="分年度" note="主指标和 S 减 D，百分点">
      <ComposedChart data={data}>
        {axes(t)}
        <Legend wrapperStyle={{ fontSize: 12 }} />
        <ReferenceLine y={0} stroke={t.muted} />
        <Bar dataKey="main" name="主指标" fill={t.accent} isAnimationActive={false} />
        <Bar dataKey="s_d" name="S 减 D" fill={SERIES[2]} isAnimationActive={false} />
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
  lines: { key: string; name: string; color?: string; dashed?: boolean }[];
  yFormat?: (v: number) => string;
  size?: "" | "small" | "tall";
  zero?: boolean;
}) {
  const t = useTheme();
  return (
    <ChartFrame title={title} note={note} size={size}>
      <LineChart data={data}>
        {axes(t, yFormat)}
        {lines.length > 1 && <Legend wrapperStyle={{ fontSize: 12 }} />}
        {zero && <ReferenceLine y={0} stroke={t.muted} />}
        {lines.map((l, i) => (
          <Line
            key={l.key}
            dataKey={l.key}
            name={l.name}
            stroke={l.color ?? SERIES[i % SERIES.length]}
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

/** 一只股票的评级历史：名次百分位的线，点的颜色是当天的档位；多个模型叠在一起。 */
export function TickerChart({ h, models }: { h: TickerHistory; models: string[] }) {
  const t = useTheme();
  const byDay = new Map<string, Record<string, unknown>>();
  for (const r of [...h.rows].reverse()) {
    if (!models.includes(r.model_version)) continue;
    const row = byDay.get(r.as_of) ?? { x: r.as_of };
    row[r.model_version] = r.percentile;
    row[`${r.model_version}_g`] = r.grade;
    byDay.set(r.as_of, row);
  }
  const data = [...byDay.values()];
  const dot = (model: string) =>
    function GradeDot(props: { cx?: number; cy?: number; payload?: Record<string, unknown> }) {
      const { cx, cy, payload } = props;
      if (cx === undefined || cy === undefined || !payload || payload[model] == null) return <g />;
      return <circle cx={cx} cy={cy} r={3} fill={gradeColor(payload[`${model}_g`] as Grade)} stroke="none" />;
    };
  return (
    <ChartFrame title="名次百分位" note="越高越好；点的颜色是当天的档位" size="tall">
      <LineChart data={data}>
        {axes(t, (v) => `${v}`)}
        <Legend wrapperStyle={{ fontSize: 12 }} />
        {models.map((m, i) => (
          <Line key={m} dataKey={m} name={m} stroke={SERIES[i % SERIES.length]} strokeWidth={1.2} dot={dot(m)} isAnimationActive={false} connectNulls />
        ))}
      </LineChart>
    </ChartFrame>
  );
}
