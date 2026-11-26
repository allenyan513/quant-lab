/** Scores (/s/<strategy>/scores): is this strategy's current version accurate. Published grades are checked against real price moves once the answers are known
 * (backend quantlab/sweetvaluelab/scores.py). A version is just a label (Allen 2026-11-25): the dropdown at the top right defaults to the current version, pick one only to see history;
 * a line at the bottom records how many times the version changed. Changing version is a local command only (ql versions release), not offered in the console: it has to backfill a year of history first. */
import { useSearchParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Model, Models } from "../api/types";
import { fieldStyle, InlineField, Load } from "../components/console";
import { VersionScores } from "../components/VersionScores";
import { PageHead, PageSection } from "../design/public-chrome";
import { Empty, Panel } from "../design/ui";
import { useProductInfo, useProductKey } from "../lib/product";

const isCurrent = (m: Model) => m.role === "primary";

export default function Scores() {
  const product = useProductKey();
  const info = useProductInfo();
  const q = useApi<Models>(`/models?product=${encodeURIComponent(product)}`);
  const [params, setParams] = useSearchParams();
  const versions = [...(q.data?.models ?? [])]
    .filter((m) => m.product === product)
    .sort((a, b) => Number(isCurrent(b)) - Number(isCurrent(a)) || b.model_version.localeCompare(a.model_version, undefined, { numeric: true }));
  const current = versions.find(isCurrent);
  const picked = params.get("version") ?? current?.model_version ?? versions[0]?.model_version;
  const pick = (
    <InlineField label="Version">
      <select value={picked ?? ""} onChange={(e) => setParams(e.target.value === current?.model_version ? {} : { version: e.target.value })} style={fieldStyle}>
        {versions.map((m) => (
          <option key={m.model_version} value={m.model_version}>
            {m.model_version}
            {isCurrent(m) ? " (current)" : ""}
          </option>
        ))}
      </select>
    </InlineField>
  );
  return (
    <>
      <PageHead title="Scores" lede="Published grades, checked against actual returns once the answer is known" action={versions.length > 1 ? pick : undefined} />
      <PageSection pad="bottom">
        <Load q={q} what="versions">
          {() =>
            !picked ? (
              <Panel flush>
                <Empty>This strategy has not published any version yet.</Empty>
              </Panel>
            ) : (
              <div className="cx-stack">
                <VersionScores key={picked} version={picked} info={info} />
                <History versions={versions} />
              </div>
            )
          }
        </Load>
      </PageSection>
    </>
  );
}

/** One small line: how many times the version changed. "v5 since 2026-11-24; before: v2 (11-03 to 11-23), v1 (10-30 to 11-02)". */
function History({ versions }: { versions: Model[] }) {
  const terms = versions
    .flatMap((m) => m.assignments.filter((a) => a.role === "primary").map((a) => ({ v: m.model_version, ...a })))
    .sort((a, b) => b.effective_from.localeCompare(a.effective_from));
  if (!terms.length) return null;
  const [now, ...before] = terms;
  return (
    <p className="ui-meta">
      <span className="num">
        {now.v} since {now.effective_from}{now.effective_to && ` until ${now.effective_to}`}
        {before.length > 0 && `; before: ${before.map((t) => `${t.v} (${t.effective_from} to ${t.effective_to})`).join(", ")}`}
      </span>
      . To switch versions, run <code className="num">ql versions release</code> on your machine (it backfills a year of history first).
    </p>
  );
}
