/** 总览：数据和两个产品今天的状态、没处理的告警、最近 45 天的格子图。每 60 秒刷新。 */
import { Link } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { BoardCell, Overview as O } from "../api/types";
import { Load, ProductStatus } from "../components/console";
import { PageHead, PageSection } from "../design/public-chrome";
import { KpiCell, KpiStrip, Panel, PanelHead, Pill, Row, Stack } from "../design/ui";
import { day, time } from "../lib/format";
import { PRODUCT_NAME, ROLE_NAME, runState } from "../lib/grades";

export default function Overview() {
  const q = useApi<O>("/overview", { refresh: 60 });
  return (
    <>
      <PageHead title="总览" lede={q.data ? `该评 ${q.data.as_of} · 现在 ${time(q.data.now)}（美东）· 每 60 秒刷新` : "每 60 秒刷新"} />
      <PageSection pad="bottom">
        <Load q={q}>
          {(o) => (
            <div className="cx-stack">
              {o.alerts.length > 0 && (
                <Panel flush>
                  <PanelHead title="要看的事" note={`${o.alerts.length} 条`} />
                  {o.alerts.map((a, i) => (
                    <Row key={i} href={a.link ?? undefined} height={44}>
                      <Pill tone={a.level === "block" ? "down" : "warn"}>{a.level === "block" ? "要处理" : "提醒"}</Pill>
                      <Stack primary={a.text} grow />
                      {a.link && <span className="c-accent-ink">去看 →</span>}
                    </Row>
                  ))}
                </Panel>
              )}
              <Status o={o} />
              <Panel flush>
                <PanelHead title="最近 45 天" note="每个模型每天一格；点一格看那天的评级或运行">
                  <Legend />
                </PanelHead>
                <Board cells={o.board} />
              </Panel>
            </div>
          )}
        </Load>
      </PageSection>
    </>
  );
}

function Status({ o }: { o: O }) {
  const d = o.data;
  const failed = d.checks.block_failed + d.checks.warn_failed;
  const products = o.products.filter((p) => p.product === "grades" || p.primary);
  return (
    <KpiStrip columns={1 + products.length}>
      <KpiCell
        label="数据更新到"
        value={day(d.updated_through)}
        tone={d.checks.block_failed > 0 ? "down" : undefined}
        sub={
          <>
            检查（{day(d.checks.day)}）：
            {failed === 0 ? (
              "全部通过"
            ) : (
              <Link to="/data/checks" className="c-down">
                {d.checks.block_failed > 0 && `${d.checks.block_failed} 项阻断级没过 `}
                {d.checks.warn_failed > 0 && `${d.checks.warn_failed} 项提醒`}
              </Link>
            )}
            {" · "}版本 <span className="num">{d.version ?? "—"}</span>
          </>
        }
      />
      {products.map((p) => (
        <KpiCell
          key={p.product}
          label={`${PRODUCT_NAME[p.product]} · ${p.as_of}`}
          value={<ProductStatus state={p.state} size="md" />}
          sub={
            <>
              主模型 {p.primary ?? "—"}
              {p.published_at && ` · ${time(p.published_at)} 发布`}
              {" · "}最近一次：
              {p.last_published ? (
                <Link to={`/grades/${p.last_published.as_of}/${p.last_published.model_version}`} className="c-accent-ink">
                  {p.last_published.as_of} {p.last_published.model_version}（第 {p.last_published.seq} 号）
                </Link>
              ) : (
                "—"
              )}
            </>
          }
        />
      ))}
    </KpiStrip>
  );
}

function cellClass(c: BoardCell): string {
  if (c.published || c.status === "succeeded") return "cx-cell cx-cell-up";
  if (c.status === "running") return "cx-cell cx-cell-accent";
  if (c.status === "failed" || c.status === "conflict") return "cx-cell cx-cell-down";
  if (c.status === "closed") return "cx-cell cx-cell-closed";
  if (c.status === "duplicate") return "cx-cell cx-cell-muted";
  return "cx-cell";
}

function Legend() {
  const items: [string, string][] = [
    ["cx-cell-up", "已发布 / 成功"],
    ["cx-cell-down", "失败 / 冲突"],
    ["cx-cell-accent", "运行中"],
    ["cx-cell-muted", "重复"],
    ["", "没有运行"],
  ];
  return (
    <span className="cx-inline ui-meta">
      {items.map(([c, t]) => (
        <span key={t}>
          <i className={`cx-cell cx-legend ${c}`} />
          {t}
        </span>
      ))}
    </span>
  );
}

function Board({ cells }: { cells: BoardCell[] }) {
  if (!cells.length) return <p className="ui-empty">最近 45 天没有运行记录。</p>;
  const days = [...new Set(cells.map((c) => c.as_of))].sort();
  const order = ["data", "features", "grades", "grades_short"];
  const rows = [...new Map(cells.map((c) => [`${c.product}|${c.model_version}`, c])).values()].sort(
    (a, b) => order.indexOf(a.product) - order.indexOf(b.product) || a.model_version.localeCompare(b.model_version),
  );
  const at = new Map(cells.map((c) => [`${c.product}|${c.model_version}|${c.as_of}`, c]));
  const label = (c: BoardCell) =>
    c.model_version === "-" ? PRODUCT_NAME[c.product] : `${c.model_version}${c.product === "grades_short" ? "（短期）" : ""}`;
  return (
    <div className="cx-board x-scroll cx-foot">
      <table>
        <thead>
          <tr>
            <th />
            {days.map((d) => (
              <th key={d} className="cx-day num">
                {d.slice(5)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={`${r.product}|${r.model_version}`}>
              <th className="cx-model">
                {label(r)}
                {r.role !== "primary" && r.model_version !== "-" && <span className="c-muted"> {ROLE_NAME[r.role] ?? r.role}</span>}
              </th>
              {days.map((d) => {
                const c = at.get(`${r.product}|${r.model_version}|${d}`);
                if (!c)
                  return (
                    <td key={d}>
                      <span className="cx-cell" title={`${d} 没有运行`} />
                    </td>
                  );
                const s = runState(c.status, c.error_kind, c.published);
                const to =
                  c.published && (c.product === "grades" || c.product === "grades_short")
                    ? `/grades/${c.as_of}/${c.model_version}${c.product === "grades_short" ? "?product=grades_short" : ""}`
                    : `/runs${qs({ product: c.product, model: c.model_version === "-" ? undefined : c.model_version, from: c.as_of, to: c.as_of })}`;
                return (
                  <td key={d}>
                    <Link to={to} className={cellClass(c)} title={`${c.as_of} ${label(c)}：${s.text}（第 ${c.attempt} 次）`} />
                  </td>
                );
              })}
            </tr>
          ))}
        </tbody>
      </table>
    </div>
  );
}
