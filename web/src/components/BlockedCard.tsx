/** "数据卡住了"的卡片：每日更新的阻断级检查没过、数据没提交时，说清卡在哪一项、哪只证券、怎么放行。
 *  没卡住什么都不显示。总览和数据的各个分页顶上都放一张（GET /api/data/blocked）。 */
import { Link } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Blocked, BlockedCheck, Release } from "../api/types";
import { Panel, PanelHead, Pill } from "../design/ui";
import { day, num, time } from "../lib/format";
import { issueDetail, issueKind } from "../lib/issues";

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
                  <div key={`${i.kind}|${i.sid}|${i.day}`} className="cx-stack-sm">
                    <div className="cx-inline">
                      <Link to={`/data/securities/${i.symbol ?? i.sid}`} className="num c-accent-ink">
                        {i.symbol ?? `sid ${i.sid}`}
                      </Link>
                      <span className="num">{i.day}</span>
                      <span className="ui-meta">
                        比例 <span className="num">{num(i.ratio)}</span>，折算后是前一天的 <span className="num">{num(i.move)}</span> 倍
                      </span>
                      <Pill tone={i.verdict ? "up" : "warn"}>{i.verdict ? VERDICT[i.verdict] : "没判"}</Pill>
                    </div>
                    {i.issues.map((x) => (
                      <Link key={x.id} to="/data/review?view=issues" className="ui-meta">
                        同一只证券没处理的问题 #{x.id}：{issueKind(x.kind)}（<span className="num">{day(x.created_at)}</span>）{issueDetail(x.detail)} →
                      </Link>
                    ))}
                  </div>
                ))}
              </div>
            )}
          </div>
        ))}
        <When release={b.release} pending={b.pending} needsCode={b.checks.some((c) => c.fix === "code")} />
      </div>
    </Panel>
  );
}

/** 判完什么时候生效、哪几天要手动补跑（按什么顺序）。时刻是美东时间。 */
function When({ release: r, pending, needsCode }: { release: Release; pending: number; needsCode: boolean }) {
  const run = r.next_run.slice(5, 16).replace("T", " ");
  return (
    <div className="cx-stack-sm">
      <div className="cx-inline">
        <Pill tone="muted">什么时候生效</Pill>
      </div>
      <p>
        {needsCode
          ? "有一项要改代码：修好合到 main 以后，下一次定时才会放行。"
          : pending
            ? `还有 ${pending} 条没判。判完以后，下一次定时（约 ${run}，美东）重试数据更新，放行后评 ${r.next_as_of}。`
            : `下一次定时约 ${run}（美东）重试数据更新，放行后评 ${r.next_as_of}。GitHub 的定时常常晚几分钟到半小时。`}
      </p>
      {r.manual.length > 0 && (
        <p>
          这几天的评级定时不会补，放行后要手动补跑：
          <a href={r.actions_url} target="_blank" rel="noreferrer" className="c-accent-ink">
            Actions → daily → Run workflow
          </a>
          ，一次填一个评级日，按这个顺序：<span className="num">{r.manual.join(" → ")}</span>。
          最晚那天先跑，数据一次取齐，前面几天跳过取数据。不想等定时，也可以现在就从最晚那天开始。
        </p>
      )}
    </div>
  );
}
