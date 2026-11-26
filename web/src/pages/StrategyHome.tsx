/** Summary of one strategy: what it grades, which version is current, the latest release, whether it is published externally. */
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
            const state = !s ? null : s.state === "no_primary" && !info?.needs_primary ? { text: "Trial run", tone: "muted" as const } : productState(s.state);
            const latest = days.data?.days[0];
            return (
              <div className="cx-stack">
                <KpiStrip columns={4}>
                  <KpiCell label={`Today · ${ov.as_of}`} value={state?.text ?? "—"} tone={state?.tone === "up" ? "up" : state?.tone === "down" ? "down" : undefined} sub={s?.primary ? `Current version ${s.primary}` : "No version published yet"} />
                  <KpiCell label="Current version" value={role("primary").join(", ") || "—"} sub={role("primary")[0] ? <ScoreLine b={scores.data?.by_version[role("primary")[0]]} recent /> : `${models.data?.models.length ?? 0} versions in total`} />
                  <KpiCell label="Last published" value={lp?.as_of ?? latest ?? "—"} sub={lp ? `${lp.model_version} · No. ${lp.seq} · ${time(lp.published_at, false)}` : latest ? `${days.data?.model} (not the current version)` : "Never published"} />
                  <KpiCell label="Public" value={info?.v1_prefix ? "Public" : "Not public"} tone={info?.v1_prefix ? undefined : "muted"} sub={info?.v1_prefix ? <span className="num">{info.v1_prefix}</span> : "Not visible on the website yet"} />
                </KpiStrip>
                <Panel flush>
                  <PanelHead title="This strategy" />
                  <Facts
                    rows={[
                      { label: "What it grades", value: info?.summary ?? "—" },
                      { label: "Horizon", value: info?.horizon ?? "—" },
                      { label: "Daily grade-change limit", value: info ? `${num(info.max_daily_changed * 100, 0)}% (not published above this)` : "—" },
                      { label: "Must publish on time daily", value: info?.needs_primary ? "Yes: alerts if not published on time" : "No: still a trial run" },
                      { label: "Study names", value: <span className="num">{info?.studies.join(", ") || "—"}</span> },
                      { label: "Algorithm files", value: <span className="num">{info?.algorithms.join(", ") || "None yet"}</span> },
                    ]}
                  />
                  <PanelLink href={`${base}/grades`}>View grades</PanelLink>
                </Panel>
              </div>
            );
          }}
        </Load>
      </PageSection>
    </>
  );
}
