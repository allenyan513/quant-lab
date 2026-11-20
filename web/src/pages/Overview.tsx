/** 总览：数据和两个产品今天的状态、没处理的告警、最近 45 天的格子图。每 60 秒刷新。 */
import { Link } from "react-router-dom";
import { qs } from "../api/client";
import { useApi } from "../api/hooks";
import type { BoardCell, Overview as O } from "../api/types";
import { Load } from "../components/states";
import { PageHead, ProductStatus, Tile } from "../components/ui";
import { day, time } from "../lib/format";
import { PRODUCT_NAME, ROLE_NAME, runState } from "../lib/grades";

export default function Overview() {
  const q = useApi<O>("/overview", { refresh: 60 });
  return (
    <>
      <PageHead title="总览" sub={q.data && `该评 ${q.data.as_of} · 现在 ${time(q.data.now)}（美东）· 每 60 秒刷新`} />
      <Load q={q} rows={8}>
        {(o) => (
          <div className="stack">
            {o.alerts.length > 0 && (
              <div className="stack" style={{ gap: 6 }}>
                {o.alerts.map((a, i) => (
                  <div key={i} className={`alert ${a.level}`}>
                    {a.level === "block" ? "要处理：" : "提醒："}
                    {a.text}
                    {a.link && (
                      <>
                        {" · "}
                        <Link to={a.link}>去看</Link>
                      </>
                    )}
                  </div>
                ))}
              </div>
            )}
            <Status o={o} />
            <div className="panel">
              <div className="panel-head">
                <h2>最近 45 天</h2>
                <Legend />
              </div>
              <Board cells={o.board} />
            </div>
          </div>
        )}
      </Load>
    </>
  );
}

function Status({ o }: { o: O }) {
  const d = o.data;
  const checksBad = d.checks.block_failed > 0;
  return (
    <div className="row">
      <Tile
        cls={checksBad ? "bad" : ""}
        label="数据"
        value={<span className="num">{day(d.updated_through)}</span>}
        note={
          <>
            更新到这一天 · 检查（{day(d.checks.day)}）：
            {d.checks.block_failed + d.checks.warn_failed === 0 ? (
              "全部通过"
            ) : (
              <Link to="/data/checks">
                {d.checks.block_failed > 0 && `${d.checks.block_failed} 项阻断级没过 `}
                {d.checks.warn_failed > 0 && `${d.checks.warn_failed} 项提醒`}
              </Link>
            )}
            <br />
            版本 <span className="num">{d.version ?? "—"}</span>
          </>
        }
      />
      {o.products
        .filter((p) => p.product === "grades" || p.primary)
        .map((p) => (
          <Tile
            key={p.product}
            cls={p.state.startsWith("failed") || p.state === "conflict" ? "bad" : ""}
            label={`${PRODUCT_NAME[p.product]} · ${p.as_of}`}
            value={<ProductStatus state={p.state} />}
            note={
              <>
                主模型 {p.primary ?? "—"}
                {p.published_at && ` · ${time(p.published_at)} 发布`}
                <br />
                最近一次发布：
                {p.last_published ? (
                  <Link to={`/grades/${p.last_published.as_of}/${p.last_published.model_version}`}>
                    {p.last_published.as_of} {p.last_published.model_version}（第 {p.last_published.seq} 号）
                  </Link>
                ) : (
                  "—"
                )}
              </>
            }
          />
        ))}
    </div>
  );
}

function cellClass(c: BoardCell): string {
  if (c.published) return "ok";
  if (c.status === "running") return "wip";
  if (c.status === "failed" || c.status === "conflict") return "bad";
  if (c.status === "closed") return "closed";
  if (c.status === "duplicate" || c.status === "succeeded") return c.status === "succeeded" ? "ok" : "dup";
  return "";
}

function Legend() {
  const items: [string, string][] = [
    ["var(--up)", "已发布 / 成功"],
    ["var(--down)", "失败 / 冲突"],
    ["var(--accent)", "运行中"],
    ["var(--muted-2)", "重复"],
    ["var(--panel-3)", "没有运行"],
  ];
  return (
    <div className="legend">
      {items.map(([c, t]) => (
        <span key={t}>
          <i style={{ background: c }} />
          {t}
        </span>
      ))}
    </div>
  );
}

function Board({ cells }: { cells: BoardCell[] }) {
  if (!cells.length) return <div className="empty">最近 45 天没有运行记录。</div>;
  const days = [...new Set(cells.map((c) => c.as_of))].sort();
  const order = ["data", "features", "grades", "grades_short"];
  const rows = [...new Map(cells.map((c) => [`${c.product}|${c.model_version}`, c])).values()].sort(
    (a, b) => order.indexOf(a.product) - order.indexOf(b.product) || a.model_version.localeCompare(b.model_version),
  );
  const at = new Map(cells.map((c) => [`${c.product}|${c.model_version}|${c.as_of}`, c]));
  const label = (c: BoardCell) =>
    c.model_version === "-" ? PRODUCT_NAME[c.product] : `${c.model_version}${c.product === "grades_short" ? "（短期）" : ""}`;
  return (
    <div className="board">
      <table>
        <thead>
          <tr>
            <th />
            {days.map((d) => (
              <th key={d} className="day num">
                {d.slice(5)}
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {rows.map((r) => (
            <tr key={`${r.product}|${r.model_version}`}>
              <th className="model">
                {label(r)}
                {r.role !== "primary" && r.model_version !== "-" && <span className="meta"> {ROLE_NAME[r.role] ?? r.role}</span>}
              </th>
              {days.map((d) => {
                const c = at.get(`${r.product}|${r.model_version}|${d}`);
                if (!c) return <td key={d}><span className="cell" title={`${d} 没有运行`} /></td>;
                const s = runState(c.status, c.error_kind, c.published);
                const to =
                  c.published && (c.product === "grades" || c.product === "grades_short")
                    ? `/grades/${c.as_of}/${c.model_version}${c.product === "grades_short" ? "?product=grades_short" : ""}`
                    : `/runs${qs({ product: c.product, model: c.model_version === "-" ? undefined : c.model_version, from: c.as_of, to: c.as_of })}`;
                return (
                  <td key={d}>
                    <Link to={to} className={`cell ${cellClass(c)}`} title={`${c.as_of} ${label(c)}：${s.text}（第 ${c.attempt} 次）`} />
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
