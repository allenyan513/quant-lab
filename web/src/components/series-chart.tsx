import { CartesianGrid, Legend, Line, LineChart, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { C, MONO, SERIES } from "@/lib/colors";

export type Series = { key: string; name: string; values: (number | null)[]; color?: string; dashed?: boolean };

/** Several lines over one x axis (dates or months), colours in SERIES order. */
export function SeriesChart({ x, series, format, height = 240, zero }: {
  x: string[];
  series: Series[];
  format: (v: number) => string;
  height?: number;
  zero?: boolean;
}) {
  const data = x.map((xv, i) => Object.fromEntries([["x", xv], ...series.map((s) => [s.key, s.values[i]])]));
  const tick = { fontFamily: MONO, fontSize: 11, fill: C.muted };
  return (
    <div className="lab-chart" style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={data} margin={{ top: 8, right: 12, bottom: 0, left: 8 }}>
          <CartesianGrid stroke={C.border2} vertical={false} />
          <XAxis dataKey="x" tick={tick} tickLine={false} axisLine={{ stroke: C.border }} minTickGap={48} />
          <YAxis tick={tick} tickLine={false} axisLine={false} width={56} tickFormatter={format} domain={["auto", "auto"]} />
          {zero && <ReferenceLine y={0} stroke={C.muted2} />}
          <Tooltip
            formatter={(v, n) => [format(Number(v)), n]}
            labelStyle={{ fontFamily: MONO, color: C.text }}
            contentStyle={{ border: `1px solid ${C.border}`, borderRadius: 8, fontFamily: MONO, fontSize: 12 }}
          />
          {series.length > 1 && <Legend wrapperStyle={{ fontSize: 12 }} iconType="plainline" />}
          {series.map((s, i) => (
            <Line
              key={s.key}
              type="linear"
              dataKey={s.key}
              name={s.name}
              stroke={s.color ?? SERIES[i % SERIES.length]}
              strokeWidth={i === 0 ? 2 : 1.5}
              strokeDasharray={s.dashed ? "4 3" : undefined}
              dot={false}
              connectNulls
              isAnimationActive={false}
            />
          ))}
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
