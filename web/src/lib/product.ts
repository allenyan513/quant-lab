/** Which trading strategy (product) is being viewed. Pages inside a strategy hang under /s/<strategy>/...; the strategy list comes from the backend registry (GET /api/products). */
import { useParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { ProductInfo, ProductList } from "../api/types";

export const DEFAULT_PRODUCT = "grades";

/** Address of a page inside a strategy: strategyPath("grades_short", "/grades") -> /s/grades_short/grades. */
export function strategyPath(key: string, rest = ""): string {
  return `/s/${encodeURIComponent(key)}${rest}`;
}

/** The strategy in the current address; a page outside a strategy (a shared page) means the long-term grades. */
export function useProductKey(): string {
  return useParams().product ?? DEFAULT_PRODUCT;
}

/** Address prefix of the current strategy, for building in-site links: `${base}/grades`. */
export function useBase(): string {
  return strategyPath(useProductKey());
}

export function useProducts() {
  return useApi<ProductList>("/products");
}

/** Registry info of the current strategy; undefined while the list has not been fetched yet. */
export function useProductInfo(): ProductInfo | undefined {
  const key = useProductKey();
  return useProducts().data?.products.find((p) => p.key === key);
}
