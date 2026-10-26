import { CartesianGrid, Line, LineChart, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";
import { C, MONO } from "@/lib/colors";
import { int } from "@/lib/format";

/** One monthly count as a line (the overview's universe sizes). */
export function MonthChart({ months, values, name }: { months: string[]; values: number[]; name: string }) {
  const rows = months.map((m, i) => ({ m, v: values[i] }));
  const tick = { fontFamily: MONO, fontSize: 11, fill: C.muted };
  return (
    <div className="lab-chart">
      <ResponsiveContainer width="100%" height="100%">
        <LineChart data={rows} margin={{ top: 8, right: 8, bottom: 0, left: 8 }}>
          <CartesianGrid stroke={C.border2} vertical={false} />
          <XAxis dataKey="m" tick={tick} tickLine={false} axisLine={{ stroke: C.border }} minTickGap={40} />
          <YAxis tick={tick} tickLine={false} axisLine={false} width={48} tickFormatter={int} domain={["auto", "auto"]} />
          <Tooltip
            formatter={(v) => [int(Number(v)), name]}
            labelStyle={{ fontFamily: MONO, color: C.text }}
            contentStyle={{ border: `1px solid ${C.border}`, borderRadius: 8, fontFamily: MONO, fontSize: 12 }}
          />
          <Line type="monotone" dataKey="v" stroke={C.accent} strokeWidth={2} dot={false} isAnimationActive={false} />
        </LineChart>
      </ResponsiveContainer>
    </div>
  );
}
