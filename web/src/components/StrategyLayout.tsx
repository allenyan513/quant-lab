/** 一个交易策略的外框：顶上是"策略 / 名字 · 周期 · 当前版本"和这个策略的分页，下面是分页的内容（各个页面自己的页头和内容）。
 *  策略的名单来自后端的登记表；地址里的策略不在名单里时说明一下，不显示内容。 */
import { Outlet, useLocation } from "react-router-dom";
import { Breadcrumbs, PageSection, TabStrip } from "../design/public-chrome";
import { Empty, Panel } from "../design/ui";
import { useApi } from "../api/hooks";
import type { Overview } from "../api/types";
import { useBase, useProductKey, useProducts } from "../lib/product";

const TABS = [
  { key: "home", path: "", label: "Overview" },
  { key: "grades", path: "/grades", label: "Grades", also: ["/tickers"] },
  { key: "scores", path: "/scores", label: "Scores" },
  { key: "research", path: "/research", label: "Research" },
  { key: "backtests", path: "/backtests", label: "Backtests", also: ["/algorithms"] },
  { key: "runs", path: "/runs", label: "Runs" },
];

export function StrategyLayout() {
  const key = useProductKey();
  const base = useBase();
  const products = useProducts();
  const info = products.data?.products.find((p) => p.key === key);
  const current = useApi<Overview>("/overview").data?.products.find((p) => p.product === key)?.primary; // 当前版本只是个标签
  const rest = useLocation().pathname.slice(base.length);
  const on = (t: (typeof TABS)[number]) => (t.path === "" ? rest === "" || rest === "/" : [t.path, ...(t.also ?? [])].some((p) => rest === p || rest.startsWith(`${p}/`)));
  if (products.data && !info) {
    return (
      <PageSection pad="page">
        <Panel flush>
          <Empty>No strategy named "{key}". Pick one from the navigation on the left.</Empty>
        </Panel>
      </PageSection>
    );
  }
  return (
    <>
      <PageSection pad="flush">
        <Breadcrumbs items={[{ href: "/", label: "Strategies" }, { label: info ? `${info.title} · ${info.horizon}${current ? ` · ${current}` : ""}` : key }]} />
        <TabStrip items={TABS.map((t) => ({ key: t.key, href: `${base}${t.path}`, label: t.label, on: on(t) }))} />
      </PageSection>
      <Outlet />
    </>
  );
}
