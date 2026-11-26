/** 策略列表：每个交易策略一行，今天发布了没有、当前版本是哪个。总览页的第一块，点进去是这个策略。
 *  名单来自后端的登记表（GET /api/products），状态来自总览（GET /api/overview）。 */
import type { Overview, ProductInfo } from "../api/types";
import { Empty, Panel, PanelHead, Pill, Row, Stack } from "../design/ui";
import { time } from "../lib/format";
import { productState } from "../lib/grades";
import { strategyPath } from "../lib/product";

export function StrategyList({ products, overview }: { products: ProductInfo[]; overview?: Overview }) {
  return (
    <Panel flush>
      <PanelHead title="Strategies" note={`${products.length} · shared data and factors`} />
      {!products.length ? (
        <Empty>No strategies registered yet.</Empty>
      ) : (
        products.map((p) => {
          const s = overview?.products.find((x) => x.product === p.key);
          const lp = s?.last_published;
          // 还没上线的策略（不要求按时发布）没有当前版本是正常的，不标成问题
          const state = !s ? null : s.state === "no_primary" && !p.needs_primary ? { text: "Trial run", tone: "muted" as const } : productState(s.state);
          return (
            <Row key={p.key} href={strategyPath(p.key)} height={64}>
              <Stack grow primary={<b>{p.title}</b>} secondary={`${p.horizon} · ${p.summary}`} />
              <Stack
                align="right"
                primary={<span className="num">{s?.primary ? `Current version ${s.primary}` : p.needs_primary ? "No current version" : "No version published yet"}</span>}
                secondary={lp ? <span className="num">Last published {lp.as_of} · {time(lp.published_at, false)}</span> : "Current version not published yet"}
              />
              {state && <Pill tone={state.tone}>{state.text}</Pill>}
              <Pill tone={p.v1_prefix ? "accent" : "muted"}>{p.v1_prefix ? "Public" : "Internal"}</Pill>
            </Row>
          );
        })
      )}
    </Panel>
  );
}
