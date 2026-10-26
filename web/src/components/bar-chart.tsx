import { Bar, BarChart, CartesianGrid, Cell, ReferenceLine, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { C, MONO } from "@/lib/colors";

/** One bar per label, green above zero and orange below (IC by year, fifths). */
export function Bars({ rows, format, name, height = 220 }: { rows: { x: string; v: number | null }[]; format: (v: number) => string; name: string; height?: number }) {
  const tick = { fontFamily: MONO, fontSize: 11, fill: C.muted };
  return (
    <div className="lab-chart" style={{ height }}>
      <ResponsiveContainer width="100%" height="100%">
        <BarChart data={rows} margin={{ top: 8, right: 12, bottom: 0, left: 8 }}>
          <CartesianGrid stroke={C.border2} vertical={false} />
          <XAxis dataKey="x" tick={tick} tickLine={false} axisLine={{ stroke: C.border }} />
          <YAxis tick={tick} tickLine={false} axisLine={false} width={56} tickFormatter={format} />
          <ReferenceLine y={0} stroke={C.muted2} />
          <Tooltip
            formatter={(v) => [format(Number(v)), name]}
            cursor={{ fill: C.border2 }}
            labelStyle={{ fontFamily: MONO, color: C.text }}
            contentStyle={{ border: `1px solid ${C.border}`, borderRadius: 8, fontFamily: MONO, fontSize: 12 }}
          />
          <Bar dataKey="v" isAnimationActive={false} maxBarSize={48}>
            {rows.map((r) => (
              <Cell key={r.x} fill={(r.v ?? 0) >= 0 ? C.up : C.down} />
            ))}
          </Bar>
        </BarChart>
      </ResponsiveContainer>
    </div>
  );
}
