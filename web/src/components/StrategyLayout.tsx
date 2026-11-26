/** Frame of one trading strategy: on top "Strategy / name · horizon · current version" and this strategy's tabs, below the tab content (each page's own header and content).
 * The strategy list comes from the backend registry; if the strategy in the address is not in the list, say so and show no content. */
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
  const current = useApi<Overview>("/overview").data?.products.find((p) => p.product === key)?.primary; // the current version is just a label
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
