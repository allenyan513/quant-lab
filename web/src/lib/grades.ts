/** 档位的颜色（全站统一，和 tokens.css 的 --g-* 相同；图表的 SVG 属性用不了 CSS 变量，所以这里再写一遍），
 *  和各种状态的中文。 */
import type { Grade } from "../api/types";

export const GRADES: Grade[] = ["S", "A", "B", "C", "D"];

export const GRADE_COLOR: Record<Grade, string> = {
  S: "#1c5cab",
  A: "#6da7ec",
  B: "#a3a29c",
  C: "#ec8b8a",
  D: "#c23a39",
};

export function gradeColor(g: string | null | undefined): string {
  return g && g in GRADE_COLOR ? GRADE_COLOR[g as Grade] : "#98a2b3";
}

/** 档位上的文字用白色还是深色（A、B、C 底色浅）。 */
export function gradeInk(g: string | null | undefined): string {
  return g === "A" || g === "B" || g === "C" ? "#101828" : "#ffffff";
}

export const REASONS: Record<string, string> = { not_found: "找不到", missing_data: "数据不全" };
export const ROLE_NAME: Record<string, string> = { primary: "主模型", shadow: "影子", test: "测试" };
export const PRODUCT_NAME: Record<string, string> = {
  grades: "长期评级",
  grades_short: "短期评级",
  data: "数据更新",
  features: "算因子",
};

export const ERROR_KIND: Record<string, string> = {
  fmp_error: "FMP 出错",
  data_not_ready: "数据还没到",
  data_check_failed: "数据检查不过",
  model_error: "模型出错",
  validate_failed: "校验不过",
  timeout: "超时",
  internal: "内部错误",
  compile: "编译",
  node_busy: "节点忙",
  backtest_error: "回测出错",
  log_incomplete: "日志不全",
  verify_mismatch: "核对不符",
};

/** 运行状态 → 中文和颜色类。 */
export function runState(status: string, errorKind?: string | null, published?: boolean): { text: string; cls: string } {
  if (published) return { text: "已发布", cls: "ok" };
  switch (status) {
    case "succeeded":
    case "completed":
      return { text: "成功", cls: "ok" };
    case "failed":
      return { text: errorKind ? `失败：${ERROR_KIND[errorKind] ?? errorKind}` : "失败", cls: "bad" };
    case "running":
      return { text: "运行中", cls: "wip" };
    case "queued":
      return { text: "排队中", cls: "wip" };
    case "conflict":
      return { text: "冲突", cls: "bad" };
    case "duplicate":
      return { text: "重复", cls: "" };
    case "closed":
      return { text: "休市", cls: "" };
    case "unknown":
      return { text: "不知道", cls: "warn" };
    default:
      return { text: status, cls: "" };
  }
}

/** /v1/status 的 state → 中文和颜色类。 */
export function productState(state: string): { text: string; cls: string } {
  if (state === "published") return { text: "已发布", cls: "ok" };
  if (state === "not_started") return { text: "还没开始", cls: "warn" };
  if (state === "no_primary") return { text: "没有主模型", cls: "" };
  if (state.startsWith("failed")) return runState("failed", state.split(":")[1]);
  return runState(state);
}
