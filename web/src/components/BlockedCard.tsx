/** "数据卡住了"的卡片：每日更新的阻断级检查没过、数据没提交时，说清卡在哪一项、哪只证券、怎么放行。
 *  没卡住什么都不显示。总览和数据的各个分页顶上都放一张（GET /api/data/blocked）。 */
import { Link } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Blocked, BlockedCheck } from "../api/types";
import { Panel, PanelHead, Pill } from "../design/ui";
import { num, time } from "../lib/format";

const FIX: Record<BlockedCheck["fix"], { label: string; tone: "accent" | "warn" | "down" }> = {
  review: { label: "要人判", tone: "accent" },
  wait: { label: "等 FMP", tone: "warn" },
  code: { label: "要改代码", tone: "down" },
};
const VERDICT = { real: "已判：是真的", wrong: "已判：是错的" } as const;

export function BlockedCard() {
  const q = useApi<Blocked>("/data/blocked", { refresh: 60 });
  const b = q.data?.blocked;
  if (!b) return null;
  return (
    <Panel flush>
      <PanelHead title={`数据卡住了：${b.day} 的更新没有提交，评级不会发布`} note={`没提交 ${b.attempts} 次 · 最近 ${time(b.last_failed_at)}`} />
      <div className="cx-pad cx-stack">
        {b.checks.map((c) => (
          <div key={c.name} className="cx-stack-sm">
            <div className="cx-inline">
              <Pill tone={FIX[c.fix].tone}>{FIX[c.fix].label}</Pill>
              <span className="num">{c.name}</span>
            </div>
            <p className="ui-muted">{c.detail}</p>
            <p>
              怎么放行：{c.how}
              {c.fix === "review" && (
                <>
                  {" "}
                  <Link to="/data/review?kind=split&view=queue" className="c-accent-ink">
                    去判 →
                  </Link>
                </>
              )}
            </p>
            {c.items.length > 0 && (
              <div className="cx-stack-sm">
                {c.items.map((i) => (
                  <div key={`${i.kind}|${i.sid}|${i.day}`} className="cx-inline">
                    <Link to={`/data/securities/${i.symbol ?? i.sid}`} className="num c-accent-ink">
                      {i.symbol ?? `sid ${i.sid}`}
                    </Link>
                    <span className="num">{i.day}</span>
                    <span className="ui-meta">
                      比例 <span className="num">{num(i.ratio)}</span>，折算后是前一天的 <span className="num">{num(i.move)}</span> 倍
                    </span>
                    <Pill tone={i.verdict ? "up" : "warn"}>{i.verdict ? VERDICT[i.verdict] : "没判"}</Pill>
                  </div>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>
    </Panel>
  );
}
