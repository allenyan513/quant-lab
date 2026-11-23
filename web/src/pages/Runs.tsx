/** 运行记录，可筛选。重跑、补跑在 GitHub Actions 里手动跑（.github/workflows/daily.yml）。 */
import { Fragment } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { Run, Runs as R } from "../api/types";
import { fieldStyle, InlineField, Load, RunStatus, textStyle, Tools } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { Chip, Empty, Panel, Td, Th } from "../design/ui";
import { duration, time } from "../lib/format";
import { PRODUCT_NAME, ROLE_NAME, runState } from "../lib/grades";
import { strategyPath, useProducts } from "../lib/product";

const ACTIONS_URL = "https://github.com/allenyan513/quant-lab/actions/workflows/daily.yml";
const STATUSES = ["", "running", "succeeded", "failed", "conflict", "duplicate", "closed"];

export default function Runs() {
  const [params] = useSearchParams();
  const nav = useNavigate();
  const f = Object.fromEntries(params.entries());
  const fixed = useParams().product; // 在某个策略里：只看这个策略的运行，不能换产品
  const product = fixed ?? f.product ?? "grades";
  const here = fixed ? `${strategyPath(fixed)}/runs` : "/daily";
  const products = useProducts().data?.products ?? [];
  const q = useApi<R>(`/runs${qs({ product, status: f.status, model: f.model, from: f.from, to: f.to, before: f.before, limit: 100 })}`, { refresh: 30 });
  const set = (k: string, v: string) => {
    const next = { ...f, [k]: v };
    delete next.before;
    if (k === "product") delete next.model;
    nav(`${here}${qs(next)}`);
  };
  return (
    <>
      <PageHead
        title={fixed ? "运行" : "每日运行"}
        lede={fixed ? "这个策略每天的评级发布记录" : "每天的数据更新、算因子和各个策略的评级发布"}
        action={
          <a href={ACTIONS_URL} target="_blank" rel="noreferrer" className="ui-meta c-accent-ink">
            重跑、补跑去 GitHub Actions →
          </a>
        }
      />
      <PageSection pad="bottom">
        <div className="cx-stack">
          <Tools>
            {!fixed && (
              <InlineField label="哪一步">
                <select value={product} onChange={(e) => set("product", e.target.value)} style={textStyle}>
                  {["data", "features", ...products.map((p) => p.key)].map((p) => (
                    <option key={p} value={p}>
                      {products.find((x) => x.key === p)?.title ?? PRODUCT_NAME[p] ?? p}
                    </option>
                  ))}
                </select>
              </InlineField>
            )}
            <InlineField label="状态">
              <select value={f.status ?? ""} onChange={(e) => set("status", e.target.value)} style={textStyle}>
                {STATUSES.map((s) => (
                  <option key={s} value={s}>
                    {s ? runState(s).text : "全部"}
                  </option>
                ))}
              </select>
            </InlineField>
            <InlineField label="模型">
              <select value={f.model ?? ""} onChange={(e) => set("model", e.target.value)} style={fieldStyle}>
                <option value="">全部</option>
                {(q.data?.models ?? []).map((m) => (
                  <option key={m}>{m}</option>
                ))}
              </select>
            </InlineField>
            <InlineField label="从">
              <input type="date" value={f.from ?? ""} onChange={(e) => set("from", e.target.value)} style={fieldStyle} />
            </InlineField>
            <InlineField label="到">
              <input type="date" value={f.to ?? ""} onChange={(e) => set("to", e.target.value)} style={fieldStyle} />
            </InlineField>
            {Object.keys(f).length > 0 && <Chip onClick={() => nav(here)}>清除筛选</Chip>}
          </Tools>
          <Load q={q} what="运行记录">
            {(d) => <Grouped runs={d.runs} more={d.next_before ? `${here}${qs({ ...f, before: d.next_before })}` : null} />}
          </Load>
        </div>
      </PageSection>
    </>
  );
}

/** 按评级日分组：每组一条日期行（"2026-11-20 · 5 次运行 · 全部已发布"），下面是那天的运行。 */
function Grouped({ runs, more }: { runs: Run[]; more: string | null }) {
  const nav = useNavigate();
  if (!runs.length)
    return (
      <Panel flush>
        <Empty>没有符合条件的运行记录。</Empty>
      </Panel>
    );
  const days = [...new Set(runs.map((r) => r.as_of))];
  // 失败原因不占一列：只在失败（或冲突）的那次运行下面多一行。成功的旧记录（QC 时期）有的也带着 error 文字，不算
  const failed = (r: Run) => (r.status === "failed" || r.status === "conflict") && !!r.error;
  const cols = 7;
  const summary = (rs: Run[]) => {
    const ok = rs.filter((r) => r.published_seq !== null || r.status === "succeeded").length;
    const bad = rs.filter((r) => r.status === "failed" || r.status === "conflict").length;
    if (ok === rs.length) return rs[0].product.startsWith("grades") ? "全部已发布" : "全部成功";
    return [ok && `${ok} 次成功`, bad && `${bad} 次失败`, rs.length - ok - bad && `${rs.length - ok - bad} 次其他`].filter(Boolean).join(" · ");
  };
  return (
    <Panel flush>
      <div className="cx-scroll">
        <table>
          <thead>
            <tr>
              <Th width={80}>开始</Th>
              <Th width={150}>模型 · 角色</Th>
              <Th width={180}>状态</Th>
              <Th align="right" width={110}>
                用时
              </Th>
              <Th width={130}>代码</Th>
              <Th width={110}>数据版本</Th>
              <Th className="cx-fill" />
            </tr>
          </thead>
          <tbody>
            {days.map((day) => {
              const rs = runs.filter((r) => r.as_of === day);
              return (
                <Fragment key={day}>
                  <tr className="cx-group">
                    <Td colSpan={cols}>
                      <span className="num c-text">{day}</span> · {rs.length} 次运行 · {summary(rs)}
                    </Td>
                  </tr>
                  {rs.map((r) => (
                    <Fragment key={r.run_id}>
                    <tr className="cx-click" onClick={() => nav(`/daily/${r.run_id}`)}>
                      <Td className="num">{time(r.started_at, false)}</Td>
                      <Td className="ui-nw">
                        <span className="num">{r.model_version === "-" ? PRODUCT_NAME[r.product] : r.model_version}</span>
                        {r.model_version !== "-" && <span className="c-muted"> · {ROLE_NAME[r.role] ?? r.role}</span>}
                      </Td>
                      <Td className="ui-nw">
                        <RunStatus status={r.status} errorKind={r.error_kind} published={r.published_seq !== null} />
                        {r.attempt > 1 && <span className="ui-meta"> 第 {r.attempt} 次</span>}
                      </Td>
                      <Td num>{duration(r.started_at, r.finished_at)}</Td>
                      <Td className="num cx-nowrap">{r.code_version ?? (r.backtest_id ? `QC ${r.backtest_id.slice(0, 7)}` : "—")}</Td>
                      <Td className="num" color="var(--muted)">
                        <span title={r.data_version ?? undefined}>{r.data_version ? `…${r.data_version.slice(-6)}` : "—"}</span>
                      </Td>
                      <Td className="cx-fill" />
                    </tr>
                    {failed(r) && (
                      <tr className="cx-click" onClick={() => nav(`/daily/${r.run_id}`)}>
                        <Td />
                        <Td colSpan={cols - 1} className="cx-wrap" color="var(--down-ink)">
                          {r.error}
                        </Td>
                      </tr>
                    )}
                    </Fragment>
                  ))}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      </div>
      {more && (
        <div className="cx-foot">
          <Link to={more} className="c-accent-ink">
            更早的 →
          </Link>
        </div>
      )}
    </Panel>
  );
}
