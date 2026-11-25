/** 一个策略的概况：它评的是什么、现在用哪个版本、最近一次发布、有没有对外。 */
import { useApi } from "../api/hooks";
import type { GradeDays, Models, Overview, Scores } from "../api/types";
import { Load } from "../components/console";
import { ScoreLine } from "../components/VersionScores";
import { PageHead, PageSection } from "../design/public-chrome";
import { Facts, KpiCell, KpiStrip, Panel, PanelHead, PanelLink } from "../design/ui";
import { num, time } from "../lib/format";
import { productState } from "../lib/grades";
import { useBase, useProductInfo, useProductKey } from "../lib/product";

export default function StrategyHome() {
  const key = useProductKey();
  const base = useBase();
  const info = useProductInfo();
  const o = useApi<Overview>("/overview", { refresh: 60 });
  const models = useApi<Models>(`/models?product=${encodeURIComponent(key)}`);
  const days = useApi<GradeDays>(`/grades/days?product=${encodeURIComponent(key)}`);
  const scores = useApi<Scores>(`/scores?product=${encodeURIComponent(key)}`);
  return (
    <>
      <PageHead title={info?.title ?? key} lede={info?.summary} />
      <PageSection pad="bottom">
        <Load q={o}>
          {(ov) => {
            const s = ov.products.find((x) => x.product === key);
            const lp = s?.last_published;
            const role = (r: string) => (models.data?.models ?? []).filter((m) => m.role === r).map((m) => m.model_version);
            const state = !s ? null : s.state === "no_primary" && !info?.needs_primary ? { text: "试跑中", tone: "muted" as const } : productState(s.state);
            const latest = days.data?.days[0];
            return (
              <div className="cx-stack">
                <KpiStrip columns={4}>
                  <KpiCell label={`今天 · ${ov.as_of}`} value={state?.text ?? "—"} tone={state?.tone === "up" ? "up" : state?.tone === "down" ? "down" : undefined} sub={s?.primary ? `当前版本 ${s.primary}` : "还没有发布过版本"} />
                  <KpiCell label="当前版本" value={role("primary").join("、") || "—"} sub={role("primary")[0] ? <ScoreLine b={scores.data?.by_version[role("primary")[0]]} recent /> : `一共 ${models.data?.models.length ?? 0} 个版本`} />
                  <KpiCell label="最近一次发布" value={lp?.as_of ?? latest ?? "—"} sub={lp ? `${lp.model_version} · 第 ${lp.seq} 号 · ${time(lp.published_at, false)}` : latest ? `${days.data?.model}（不是当前版本）` : "还没有发布过"} />
                  <KpiCell label="对外" value={info?.v1_prefix ? "已对外" : "未对外"} tone={info?.v1_prefix ? undefined : "muted"} sub={info?.v1_prefix ? <span className="num">{info.v1_prefix}</span> : "网站还看不到"} />
                </KpiStrip>
                <Panel flush>
                  <PanelHead title="这个策略" />
                  <Facts
                    rows={[
                      { label: "评的是什么", value: info?.summary ?? "—" },
                      { label: "周期", value: info?.horizon ?? "—" },
                      { label: "每天换档的上限", value: info ? `${num(info.max_daily_changed * 100, 0)}%（超过就不发布）` : "—" },
                      { label: "是否要求每天按时发布", value: info?.needs_primary ? "是：没按时发布会告警" : "否：还在试跑" },
                      { label: "研究的名字", value: <span className="num">{info?.studies.join("、") || "—"}</span> },
                      { label: "算法文件", value: <span className="num">{info?.algorithms.join("、") || "还没有"}</span> },
                    ]}
                  />
                  <PanelLink href={`${base}/grades`}>看评级</PanelLink>
                </Panel>
              </div>
            );
          }}
        </Load>
      </PageSection>
    </>
  );
}
