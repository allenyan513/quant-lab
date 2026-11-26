/** 成绩（/s/<策略>/scores）：这个策略现在的版本准不准。发布出去的评级，等答案揭晓以后和真实的涨跌对一遍
 *  （后端 quantlab/sweetvaluelab/scores.py）。版本只是个标签（Allen 2026-11-25）：右上角的下拉框默认是当前版本，想看历史版本才去选；
 *  底下一行记换过几次版本。换版本只在本机用命令（ql versions release），后台不提供：它要先补一年历史。 */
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

/** 一行小字：换过几次版本。"v5 从 2026-11-24 起；之前：v2（11-03 到 11-23）、v1（10-30 到 11-02）"。 */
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
