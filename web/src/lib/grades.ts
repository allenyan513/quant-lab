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

export const REASONS: Record<string, string> = { not_found: "找不到", missing_data: "数据不全" };
/** 运行记录的 role 怎么叫。shadow = 那天不是当前版本的发布（发布新版本前补的历史；2026-11-25 以前还有每天并排跑的影子）。 */
export const ROLE_NAME: Record<string, string> = { primary: "当前版本", shadow: "非当前", test: "测试" };
export const PRODUCT_NAME: Record<string, string> = {
  grades: "长期评级",
  grades_short: "短期信号",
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

export type State = { text: string; tone: PillTone };

/** 运行状态 → 中文和 Terminal 的颜色：绿 = 好，橙红 = 坏，蓝 = 进行中，琥珀 = 该有还没有，其余灰。 */
export function runState(status: string, errorKind?: string | null, published?: boolean): State {
  if (published) return { text: "已发布", tone: "up" };
  switch (status) {
    case "succeeded":
    case "completed":
      return { text: "成功", tone: "up" };
    case "failed":
      return { text: errorKind ? `失败：${ERROR_KIND[errorKind] ?? errorKind}` : "失败", tone: "down" };
    case "running":
      return { text: "运行中", tone: "accent" };
    case "queued":
      return { text: "排队中", tone: "accent" };
    case "conflict":
      return { text: "冲突", tone: "down" };
    case "duplicate":
      return { text: "重复", tone: "muted" };
    case "closed":
      return { text: "休市", tone: "muted" };
    case "unknown":
      return { text: "不知道", tone: "warn" };
    default:
      return { text: status, tone: "muted" };
  }
}

/** /v1/status 的 state → 中文和颜色。 */
export function productState(state: string): State {
  if (state === "published") return { text: "已发布", tone: "up" };
  if (state === "not_started") return { text: "还没开始", tone: "warn" };
  if (state === "no_primary") return { text: "没有当前版本", tone: "muted" };
  if (state.startsWith("failed")) return runState("failed", state.split(":")[1]);
  return runState(state);
}
