/** 档位和各种状态的中文，和它们在 Terminal 里的颜色（Pill 的 tone、图表用的 token 名）。
 *  这里不写颜色值：档位的颜色是 Terminal 的 .grade-S … .grade-D（terminal.css），图表从 token 里取。 */
import type { Grade } from "../api/types";
import type { PillTone } from "../design/ui";

export const GRADES: Grade[] = ["S", "A", "B", "C", "D"];

/** 图表上五档的线：Terminal 的档位配色是"两头实、里面浅"（S 实绿、A 浅绿、B 灰、C 浅橙红、D 实橙红）。
 *  浅色在白底上看不清，所以线用实色、浅的两档用虚线区分。值是 token 名，charts/ 里换成颜色。 */
export const GRADE_LINE: Record<Grade, { token: string; dashed?: boolean }> = {
  S: { token: "--up" },
  A: { token: "--up", dashed: true },
  B: { token: "--muted-2" },
  C: { token: "--down", dashed: true },
  D: { token: "--down" },
};

export const REASONS: Record<string, string> = { not_found: "Not found", missing_data: "Missing data" };
/** 运行记录的 role 怎么叫。shadow = 那天不是当前版本的发布（发布新版本前补的历史；2026-11-25 以前还有每天并排跑的影子）。 */
export const ROLE_NAME: Record<string, string> = { primary: "current version", shadow: "not current", test: "test" };
export const PRODUCT_NAME: Record<string, string> = {
  grades: "Long-term grades",
  grades_short: "Short-term signal",
  data: "Data update",
  features: "Build features",
};

export const ERROR_KIND: Record<string, string> = {
  fmp_error: "FMP error",
  data_not_ready: "data not ready",
  data_check_failed: "data check failed",
  model_error: "model error",
  validate_failed: "validation failed",
  timeout: "timeout",
  internal: "internal error",
  compile: "compile",
  node_busy: "node busy",
  backtest_error: "backtest error",
  log_incomplete: "log incomplete",
  verify_mismatch: "verify mismatch",
};

export type State = { text: string; tone: PillTone };

/** 运行状态 → 中文和 Terminal 的颜色：绿 = 好，橙红 = 坏，蓝 = 进行中，琥珀 = 该有还没有，其余灰。 */
export function runState(status: string, errorKind?: string | null, published?: boolean): State {
  if (published) return { text: "Published", tone: "up" };
  switch (status) {
    case "succeeded":
    case "completed":
      return { text: "Succeeded", tone: "up" };
    case "failed":
      return { text: errorKind ? `Failed: ${ERROR_KIND[errorKind] ?? errorKind}` : "Failed", tone: "down" };
    case "running":
      return { text: "Running", tone: "accent" };
    case "queued":
      return { text: "Queued", tone: "accent" };
    case "conflict":
      return { text: "Conflict", tone: "down" };
    case "duplicate":
      return { text: "Duplicate", tone: "muted" };
    case "closed":
      return { text: "Market closed", tone: "muted" };
    case "unknown":
      return { text: "Unknown", tone: "warn" };
    default:
      return { text: status, tone: "muted" };
  }
}

/** /v1/status 的 state → 中文和颜色。 */
export function productState(state: string): State {
  if (state === "published") return { text: "Published", tone: "up" };
  if (state === "not_started") return { text: "Not started", tone: "warn" };
  if (state === "no_primary") return { text: "No current version", tone: "muted" };
  if (state.startsWith("failed")) return runState("failed", state.split(":")[1]);
  return runState(state);
}
