import { describe, expect, it } from "vitest";
import type { Run } from "../api/types";
import { groups, sectionOf } from "../components/shell";
import { fold } from "./Runs";

const run = (attempt: number, over: Partial<Run> = {}): Run => ({
  run_id: `r${attempt}`, product: "short_7d", as_of: "2026-12-07", model_version: "v1", role: "primary", status: "failed",
  attempt, execution: null, started_at: "", finished_at: null, error_kind: "model_error", error: "KeyError", data_through: null,
  code_version: null, data_version: null, ...over,
});

describe("Records folds a streak of the same failure", () => {
  it("keeps the newest two and the oldest, folds the middle", () => {
    const rs = [9, 8, 7, 6, 5, 4, 3, 2, 1].map((a) => run(a));
    const out = fold([run(10, { status: "succeeded", error: null }), ...rs]);
    expect(out.map((x) => (x.kind === "run" ? x.run.attempt : `fold ${x.runs.map((r) => r.attempt).join(",")}`))).toEqual([
      10, 9, 8, "fold 7,6,5,4,3,2", 1,
    ]);
  });
  it("leaves three or fewer, and different errors, alone", () => {
    expect(fold([run(3), run(2), run(1)]).every((x) => x.kind === "run")).toBe(true);
    expect(fold([run(4), run(3, { error: "other" }), run(2), run(1)]).every((x) => x.kind === "run")).toBe(true);
  });
});

describe("System group (2026-12-03)", () => {
  it("has Pipeline for everyone and Users only with the users permission; Data keeps Data and Features", () => {
    const sys = (canUsers: boolean) => groups([], canUsers).find((g) => g.label === "System")?.items.map((i) => i.label);
    expect(sys(false)).toEqual(["Pipeline"]);
    expect(sys(true)).toEqual(["Pipeline", "Users"]);
    expect(groups().find((g) => g.label === "Data")?.items.map((i) => i.label)).toEqual(["Data", "Features"]);
    expect(sectionOf("/pipeline/records/abc", groups())).toBe("/pipeline");
  });
});
