/** 版本的成绩（版本页每个版本下面）：发布出去的评级等答案揭晓以后和真实的涨跌对一遍（后端 quantlab/sweetvaluelab/scores.py）。
 *  顶上是期限和"全部 / 补的历史 / 上线以后"，四个关键数（每个下面写随机是多少），一行说明算了哪几天，
 *  下面两张图：累计 Rank IC、各档的平均收益。 */
import { useState } from "react";
import { useApi } from "../api/hooks";
import type { ProductInfo, ScoreBrief, VersionScores as S } from "../api/types";
import { CumulativeIC, GradeReturns } from "../charts";
import { Load } from "./console";
import { Grid, KpiCell, KpiStrip, Segmented } from "../design/ui";
import { num, pct } from "../lib/format";

/** 期限（交易日）怎么叫：21 的倍数叫"N 个月"，别的叫"N 个交易日"。 */
export function horizonName(h: number): string {
  return h % 21 === 0 ? `${h / 21} 个月` : `${h} 个交易日`;
}

/** 上线以后够这么多天就默认看上线以后，不够就看全部。 */
const LIVE_ENOUGH = 20;

const SEGMENTS = [
  { key: "all", label: "全部" },
  { key: "history", label: "补的历史" },
  { key: "live", label: "上线以后" },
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
    <Load q={shown} what="成绩">
      {(s) => <Body s={s} info={info} segment={seg} onSegment={setSegment} onHorizon={setHorizon} />}
    </Load>
  );
}

function Body({ s, info, segment, onSegment, onHorizon }: { s: S; info?: ProductInfo; segment: Segment; onSegment: (v: Segment) => void; onHorizon: (h: number) => void }) {
  const official = info?.score_horizons[0] ?? s.horizons[0]?.horizon;
  const beat = s.main_metric === "beat";
  const unit = horizonName(s.horizon);
  if (!s.horizons.some((h) => h.days > 0))
    return <p className="ui-meta">还没有揭晓了答案的评级日。答案要等 {horizonName(official ?? s.horizon)} 以后，揭晓了每日流水线会算好。</p>;
  return (
    <div className="cx-stack">
      <div className="cx-inline">
        <Segmented
          mono
          options={s.horizons.map((h) => ({ key: String(h.horizon), label: `${horizonName(h.horizon)}${h.horizon === official ? "（正式）" : ""} · ${h.days} 天` }))}
          value={String(s.horizon)}
          onChange={(v) => onHorizon(Number(v))}
        />
        <Segmented options={SEGMENTS} value={segment} onChange={onSegment} />
      </div>
      <KpiStrip columns={4}>
        <KpiCell label="Rank IC 均值" value={num(s.ic_mean, 3)} sub="随机 = 0" />
        <KpiCell label="t 值" value={num(s.ic_t, 1)} tone={tTone(s.ic_t)} sub="≥ 2 算显著" />
        <KpiCell label="IC > 0 的天数" value={pct(s.ic_positive, 0)} sub="随机 ≈ 50%" />
        {beat ? (
          <KpiCell label="S 档跑赢 SPY − 全部" value={s.beat === null ? "—" : `${num(s.beat * 100, 1)} pp`} tone={tTone(s.beat_t)} sub={`t ${num(s.beat_t, 1)} · 随机 = 0`} />
        ) : (
          <KpiCell label="S 档 − D 档" value={pct(s.spread, 2)} tone={tTone(s.spread_t)} sub={`${unit}平均收益差 · t ${num(s.spread_t, 1)}`} />
        )}
      </KpiStrip>
      <p className="ui-meta">
        算数的 {s.days} 个评级日{s.first && `（${s.first} 到 ${s.last}）`}，答案 = {unit}后的涨幅
        {s.in_sample_days > 0 && `；训练见过的 ${s.in_sample_days} 天不算，图上画灰`}
        {official !== undefined && s.horizon !== official && `；正式的期限是 ${horizonName(official)}，答案揭晓的天数还不够，这里是早期参考`}
        {s.days > 0 && s.days < 12 && "；不到 12 天，t 值不算"}
      </p>
      {s.points.length > 0 && (
        <Grid min={360}>
          <CumulativeIC points={s.points} />
          <GradeReturns grades={s.grades} note={`${unit}的平均收益 %；虚线是全部评上级的平均；从 S 到 D 一档比一档低 = 分档有效`} />
        </Grid>
      )}
    </div>
  );
}

/** 一行简要的成绩（历史版本折叠时、策略概况页）："1 个月 · IC 0.025 · t 2.1 · 30 天"。 */
export function ScoreLine({ b, recent }: { b?: ScoreBrief; recent?: boolean }) {
  if (!b || !b.days) return <span>还没有成绩</span>;
  const x = recent ? b.recent : b;
  return (
    <span className="num">
      {horizonName(b.horizon)} · IC {num(x.ic_mean, 3)} · t {num(x.ic_t, 1)} · {recent ? `最近 ${x.days} 天` : `${x.days} 天`}
    </span>
  );
}
