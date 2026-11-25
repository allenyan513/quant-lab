/** 数据问题（data_issues）的种类：后端各处 ctx.issue(...) 记的 kind → 界面上的中文名。没列到的显示原样。 */
export const ISSUE_KIND: Record<string, string> = {
  new_security: "新证券",
  symbol_change_inferred: "推断的代码变更",
  symbol_change: "代码变更",
  cik_conflict: "CIK 冲突",
  delisted: "退市",
  too_many_new: "新证券太多",
  price_gap: "价格断了",
  split_pending: "拆股待定（价格还没跳）",
  split_redated: "拆股改了日子",
  fx_missing: "缺汇率",
  ff_fetch_failed: "Fama-French 没取到",
  ff_revised: "Fama-French 改了历史",
};

export const issueKind = (kind: string) => ISSUE_KIND[kind] ?? kind;

/** 详情（jsonb）排成一行："键: 值 · 键: 值"。 */
export const issueDetail = (detail: Record<string, unknown>) =>
  Object.entries(detail)
    .map(([k, v]) => `${k}: ${v}`)
    .join(" · ");
