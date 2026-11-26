/** Version scores (under each version on the versions page): published grades are checked against real price moves once the answers are known (backend quantlab/sweetvaluelab/scores.py).
 * On top are the horizon and "all / backfilled history / since launch", four key numbers (each with the random value below it), one line saying which days were counted,
 * and two charts below: cumulative Rank IC and mean return per grade. */
import { useState } from "react";
import { useApi } from "../api/hooks";
import type { ProductInfo, ScoreBrief, VersionScores as S } from "../api/types";
import { CumulativeIC, GradeReturns } from "../charts";
import { Load } from "./console";
import { Grid, KpiCell, KpiStrip, Segmented } from "../design/ui";
import { num, pct } from "../lib/format";

/** How a horizon (trading days) is named: a multiple of 21 is "N months", otherwise "N trading days". */
export function horizonName(h: number): string {
  return h % 21 === 0 ? `${h / 21} ${h === 21 ? "month" : "months"}` : `${h} trading days`;
}

/** With this many days since launch, show "since launch" by default; otherwise show all. */
const LIVE_ENOUGH = 20;

const SEGMENTS = [
  { key: "all", label: "All" },
  { key: "history", label: "Backfilled history" },
  { key: "live", label: "Since launch" },
] as const;
type Segment = (typeof SEGMENTS)[number]["key"];

const tTone = (t: number | null) => (t !== null && t >= 2 ? "up" : t !== null && t <= -2 ? "down" : undefined);

export function VersionScores({ version, info }: { version: string; info?: ProductInfo }) {
  const [horizon, setHorizon] = useState<number>();
  const [segment, setSegment] = useState<Segment>();
  const first = useApi<S>(`/scores/${encodeURIComponent(version)}${horizon ? `?horizon=${horizon}` : ""}`);
  const auto: Segment = (first.data?.horizons.find((h) => h.horizon === first.data?.horizon)?.live_days ?? 0) >= LIVE_ENOUGH ? "live" : "all";
  const seg = segment ?? auto;
  const q = useApi<S>(seg === "all" ? null : `/scores/${encodeURIComponent(version)}?segment=${seg}${horizon ? `&horizon=${horizon}` : ""}`);
  const shown = seg === "all" ? first : q;
  return (
    <Load q={shown} what="scores">
      {(s) => <Body s={s} info={info} segment={seg} onSegment={setSegment} onHorizon={setHorizon} />}
    </Load>
  );
}

function Body({ s, info, segment, onSegment, onHorizon }: { s: S; info?: ProductInfo; segment: Segment; onSegment: (v: Segment) => void; onHorizon: (h: number) => void }) {
  const official = info?.score_horizons[0] ?? s.horizons[0]?.horizon;
  const beat = s.main_metric === "beat";
  const unit = horizonName(s.horizon);
  if (!s.horizons.some((h) => h.days > 0))
    return <p className="ui-meta">No grading day has its answer yet. Answers come {horizonName(official ?? s.horizon)} later; the daily pipeline scores them then.</p>;
  return (
    <div className="cx-stack">
      <div className="cx-inline">
        <Segmented
          mono
          options={s.horizons.map((h) => ({ key: String(h.horizon), label: `${horizonName(h.horizon)}${h.horizon === official ? " (official)" : ""} · ${h.days} d` }))}
          value={String(s.horizon)}
          onChange={(v) => onHorizon(Number(v))}
        />
        <Segmented options={SEGMENTS} value={segment} onChange={onSegment} />
      </div>
      <KpiStrip columns={4}>
        <KpiCell label="Mean Rank IC" value={num(s.ic_mean, 3)} sub="random = 0" />
        <KpiCell label="t-stat" value={num(s.ic_t, 1)} tone={tTone(s.ic_t)} sub="≥ 2 is significant" />
        <KpiCell label="Days with IC > 0" value={pct(s.ic_positive, 0)} sub="random ≈ 50%" />
        {beat ? (
          <KpiCell label="S beating SPY − all" value={s.beat === null ? "—" : `${num(s.beat * 100, 1)} pp`} tone={tTone(s.beat_t)} sub={`t ${num(s.beat_t, 1)} · random = 0`} />
        ) : (
          <KpiCell label="S − D" value={pct(s.spread, 2)} tone={tTone(s.spread_t)} sub={`avg return gap over ${unit} · t ${num(s.spread_t, 1)}`} />
        )}
      </KpiStrip>
      <p className="ui-meta">
        {s.days} grading days counted{s.first && ` (${s.first} to ${s.last})`}; answer = return over the next {unit}
        {s.in_sample_days > 0 && `; ${s.in_sample_days} days seen in training are not counted (grey in the chart)`}
        {official !== undefined && s.horizon !== official && `; the official horizon is ${horizonName(official)}, which doesn't have enough answered days yet, so this is an early read`}
        {s.days > 0 && s.days < 12 && "; fewer than 12 days, so no t-stat"}
      </p>
      {s.points.length > 0 && (
        <Grid min={360}>
          <CumulativeIC points={s.points} />
          <GradeReturns grades={s.grades} note={`Avg return % over ${unit}; dashed line is the average of all graded; falling from S to D = the grades work`} />
        </Grid>
      )}
    </div>
  );
}

/** A brief one-line score (when a past version is collapsed, and on the strategy summary page): "1 month · IC 0.025 · t 2.1 · 30 days". */
export function ScoreLine({ b, recent }: { b?: ScoreBrief; recent?: boolean }) {
  if (!b || !b.days) return <span>No scores yet</span>;
  const x = recent ? b.recent : b;
  return (
    <span className="num">
      {horizonName(b.horizon)} · IC {num(x.ic_mean, 3)} · t {num(x.ic_t, 1)} · {recent ? `last ${x.days} d` : `${x.days} d`}
    </span>
  );
}
