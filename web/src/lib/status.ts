/** Labels of the various states and their colors in Terminal (Pill tone, token names used by charts).
 * No color values here: charts take them from tokens. */
import type { Grade } from "../api/types";
import type { PillTone } from "../design/ui";

/** The ruler's five buckets (quantlab/research evaluation: S best ... D worst), used only by the evaluation charts. */
export const GRADES: Grade[] = ["S", "A", "B", "C", "D"];

/** The five bucket lines on charts: "solid at the ends, light inside" (S solid green, A light green, B grey, C light orange-red, D solid orange-red).
 * Light colors are hard to see on a white background, so lines use solid colors and the two light buckets are told apart with dashes. Values are token names; charts/ turns them into colors. */
export const GRADE_LINE: Record<Grade, { token: string; dashed?: boolean }> = {
  S: { token: "--up" },
  A: { token: "--up", dashed: true },
  B: { token: "--muted-2" },
  C: { token: "--down", dashed: true },
  D: { token: "--down" },
};

/** What a pipeline step (the `product` column of a run record) is called. A live strategy's results step is named by its strategy id. */
export const STEP_NAME: Record<string, string> = {
  data: "Data update",
  features: "Build features",
  checks: "Data checks",
  suspects: "Suspect scan",
  coverage: "Factor coverage",
  results: "Results",
};
export const stepName = (step: string) => STEP_NAME[step] ?? step;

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
export function runState(status: string, errorKind?: string | null): State {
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

/** State of one day of a live strategy's result (a board cell): written / missing / failed:<kind>, plus the run states of the data and features rows. */
export function resultState(state: string): State {
  if (state === "written") return { text: "Written", tone: "up" };
  if (state === "missing") return { text: "Missing", tone: "warn" };
  if (state.startsWith("failed")) return runState("failed", state.split(":")[1] || null);
  return runState(state);
}
