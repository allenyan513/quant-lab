/** 当前在看哪个交易策略（产品）。策略里的页面都挂在 /s/<策略>/… 下面，策略的名单来自后端的登记表（GET /api/products）。 */
import { useParams } from "react-router-dom";
import { useApi } from "../api/hooks";
import type { Capabilities, ProductInfo, ProductList } from "../api/types";

export const DEFAULT_PRODUCT = "grades";

/** 一个策略里某一页的地址：strategyPath("grades_short", "/grades") → /s/grades_short/grades。 */
export function strategyPath(key: string, rest = ""): string {
  return `/s/${encodeURIComponent(key)}${rest}`;
}

/** 当前地址里的策略；不在策略里的页面（共用的页面）是长期评级。 */
export function useProductKey(): string {
  return useParams().product ?? DEFAULT_PRODUCT;
}

/** 当前策略的地址前缀，拼站内链接用：`${base}/grades`。 */
export function useBase(): string {
  return strategyPath(useProductKey());
}

export function useProducts() {
  return useApi<ProductList>("/products");
}

/** 当前策略的登记信息；名单还没取到时是 undefined。 */
export function useProductInfo(): ProductInfo | undefined {
  const key = useProductKey();
  return useProducts().data?.products.find((p) => p.key === key);
}

/** 后台能不能发起任务（重跑、补跑、新建回测）。还没取到时当作能（按钮先亮着，点了接口会说清楚）。 */
export function useCanLaunch(): { launch: boolean; actionsUrl: string } {
  const c = useApi<Capabilities>("/capabilities").data;
  return { launch: c?.launch ?? true, actionsUrl: c?.actions_url ?? "" };
}
