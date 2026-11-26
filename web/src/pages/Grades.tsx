/** Grades (one day): pick version and date -> all grades of that day. Version and date are on the right of the tab row. Shows the strategy in the address (/s/<strategy>/grades). */
import type { ReactNode } from "react";
import { Link, useLocation, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { GradeDay, GradeDays } from "../api/types";
import { fieldStyle, InlineField, Load, Tools } from "../components/console";
import { GradeCounts, GradesTable } from "../components/GradesTable";
import { PageHead, PageSection, TabStrip } from "../design/public-chrome";
import { Empty, Panel } from "../design/ui";
import { int, time } from "../lib/format";
import { ROLE_NAME } from "../lib/grades";
import { useBase, useProductKey } from "../lib/product";

/** The three tabs of grades: one day / two-version comparison / one stock. right: the tool on the right of the same row (A2). */
export function GradeTabs({ right }: { right?: ReactNode }) {
  const { pathname } = useLocation();
  const base = useBase();
  const on = pathname.includes("/grades/compare") ? "compare" : pathname.includes("/tickers") ? "ticker" : "day";
  return (
    <PageSection pad="flush">
      <div className="cx-tabrow">
        <TabStrip
          items={[
            { key: "day", href: `${base}/grades`, label: "By day", on: on === "day" },
            { key: "compare", href: `${base}/grades/compare`, label: "Compare versions", on: on === "compare" },
            { key: "ticker", href: `${base}/tickers`, label: "One stock", on: on === "ticker" },
          ]}
        />
        {right && <Tools>{right}</Tools>}
      </div>
    </PageSection>
  );
}

export default function Grades() {
  const { asOf, model } = useParams();
  const [params] = useSearchParams();
  const product = useProductKey();
  const base = useBase();
  const nav = useNavigate();
  const picked = model ?? params.get("model") ?? undefined; // when only a version is picked and no day yet, the version is in the query parameters
  const days = useApi<GradeDays>(`/grades/days${qs({ product, model: picked })}`);
  const m = picked ?? days.data?.model ?? null;
  const d = asOf ?? days.data?.days[0] ?? null;
  const go = (nextDay: string | null, nextModel: string | null) =>
    nav(nextDay && nextModel ? `${base}/grades/${nextDay}/${encodeURIComponent(nextModel)}` : `${base}/grades${qs({ model: nextModel })}`);
  const one = useApi<GradeDay>(m && d ? `/grades/${d}/${encodeURIComponent(m)}${qs({ product })}` : null);

  const tools = (
    <>
      <InlineField label="Version">
        <select value={m ?? ""} onChange={(e) => go(null, e.target.value)} style={fieldStyle}>
          {(days.data?.models ?? []).map((v) => (
            <option key={v}>{v}</option>
          ))}
        </select>
      </InlineField>
      <InlineField label="Date">
        <select value={d ?? ""} onChange={(e) => go(e.target.value, m)} style={fieldStyle}>
          {(days.data?.days ?? []).map((v) => (
            <option key={v}>{v}</option>
          ))}
        </select>
      </InlineField>
    </>
  );

  return (
    <>
      <PageHead title="Grades" lede="Grades published each day, by version and date" />
      <GradeTabs right={tools} />
      <PageSection pad="bottom">
        <Load q={days}>
          {(ds) =>
            !ds.models.length ? (
              <Panel flush>
                <Empty>This strategy has no registered versions yet. See the Versions page.</Empty>
              </Panel>
            ) : !ds.days.length || !m || !d ? (
              <Panel flush>
                <Empty>{m} has not published any grades yet.</Empty>
              </Panel>
            ) : (
              <Load q={one} what="grades">
                {(g) => (
                  <div className="cx-stack">
                    <div className="cx-stack-sm">
                      <GradeCounts rows={g.rows} />
                      <Meta g={g} />
                    </div>
                    <GradesTable rows={g.rows} csvName={`grades-${g.head.as_of}-${g.head.model_version}`} />
                  </div>
                )}
              </Load>
            )
          }
        </Load>
      </PageSection>
    </>
  );
}

/** Meta info of this day: one meta row (A4 / C4), not a panel of its own. */
function Meta({ g }: { g: GradeDay }) {
  const h = g.head;
  return (
    <p className="cx-meta">
      <span>
        {h.model_version} ({ROLE_NAME[h.role] ?? h.role})
      </span>
      <span>
        Universe <b>{h.universe_name ?? "—"}</b> · {int(h.universe_size)} stocks
      </span>
      <span>
        Data through <b>{h.data_through?.slice(5) ?? "—"}</b>
      </span>
      <span>
        No. <b>{h.published_seq}</b> · published {time(h.published_at, false)}
      </span>
      <span>
        Code <b>{h.code_version ?? "—"}</b>
      </span>
      <span title={h.data_version ?? undefined}>
        Data <b>…{h.data_version?.slice(-6) ?? "—"}</b>
      </span>
      <Link to={`/daily/${h.run_id}`} className="c-accent-ink">
        Run record →
      </Link>
    </p>
  );
}
