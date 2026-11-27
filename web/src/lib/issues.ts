/** Kinds of data issues (data_issues): the kind recorded by ctx.issue(...) around the backend -> the label shown in the UI. Kinds not listed are shown as is. */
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

/** Details (jsonb) laid out on one line: "key: value · key: value". */
export const issueDetail = (detail: Record<string, unknown>) =>
  Object.entries(detail)
    .map(([k, v]) => `${k}: ${v}`)
    .join(" · ");
