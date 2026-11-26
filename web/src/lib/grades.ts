/** Grades and the various states: their labels, and their colors in Terminal (Pill tone, token names used by charts).
 * No color values here: grade colors are Terminal's .grade-S ... .grade-D (terminal.css); charts take them from tokens. */
import type { Grade } from "../api/types";
import type { PillTone } from "../design/ui";

export const GRADES: Grade[] = ["S", "A", "B", "C", "D"];

/** The five grade lines on charts: Terminal's grade palette is "solid at the ends, light inside" (S solid green, A light green, B grey, C light orange-red, D solid orange-red).
 * Light colors are hard to see on a white background, so lines use solid colors and the two light grades are told apart with dashes. Values are token names; charts/ turns them into colors. */
export const GRADE_LINE: Record<Grade, { token: string; dashed?: boolean }> = {
  S: { token: "--up" },
  A: { token: "--up", dashed: true },
  B: { token: "--muted-2" },
  C: { token: "--down", dashed: true },
  D: { token: "--down" },
};

export const REASONS: Record<string, string> = { not_found: "Not found", missing_data: "Missing data" };
/** What a run record's role is called. shadow = a release of a version that was not current that day (history backfilled before releasing a new version; before 2026-11-25 there were also shadow runs every day side by side). */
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

/** Run status -> label and Terminal color: green = good, orange-red = bad, blue = in progress, amber = expected but missing, the rest grey. */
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

/** State of /v1/status -> label and color. */
export function productState(state: string): State {
  if (state === "published") return { text: "Published", tone: "up" };
  if (state === "not_started") return { text: "Not started", tone: "warn" };
  if (state === "no_primary") return { text: "No current version", tone: "muted" };
  if (state.startsWith("failed")) return runState("failed", state.split(":")[1]);
  return runState(state);
}
