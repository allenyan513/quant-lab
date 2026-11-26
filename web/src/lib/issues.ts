/** 数据问题（data_issues）的种类：后端各处 ctx.issue(...) 记的 kind → 界面上的中文名。没列到的显示原样。 */
export const ISSUE_KIND: Record<string, string> = {
  new_security: "New security",
  symbol_change_inferred: "Inferred symbol change",
  symbol_change: "Symbol change",
  cik_conflict: "CIK conflict",
  delisted: "Delisted",
  too_many_new: "Too many new securities",
  price_gap: "Price gap",
  split_pending: "Split pending (price hasn't moved yet)",
  split_redated: "Split re-dated",
  fx_missing: "Missing FX rate",
  ff_fetch_failed: "Fama-French fetch failed",
  ff_revised: "Fama-French revised history",
};

export const issueKind = (kind: string) => ISSUE_KIND[kind] ?? kind;

/** 详情（jsonb）排成一行："键: 值 · 键: 值"。 */
export const issueDetail = (detail: Record<string, unknown>) =>
  Object.entries(detail)
    .map(([k, v]) => `${k}: ${v}`)
    .join(" · ");
