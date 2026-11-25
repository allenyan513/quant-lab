-- 版本的成绩：每次发布出去的评级，等答案揭晓以后和真实的涨跌对一遍（research/live.py）。
-- 一行 = 一个版本、一个评级日、一个期限（horizon，交易日数）。每日流水线把刚揭晓的算好存进来，后台的版本页直接读。
-- 以前的日子用 ql versions score 一次补齐。算过的不再算：同一次发布、同一段价格，结果不会变。
create table version_scores (
  product        text not null,
  model_version  text not null,
  as_of          date not null,
  horizon        int not null,                 -- 交易日：7、21（1 个月）、63、252（12 个月）
  live           boolean not null,             -- 评级日之前就发布了（实时的）；false = 事后补的历史
  in_sample      boolean not null,             -- 训练见过的日子：成绩不算数
  n              int not null,                 -- 对上答案的股票数
  rank_ic        double precision,             -- 名次和真实涨幅的秩相关
  grade_ret      jsonb not null,               -- 各档的平均收益 {S, A, B, C, D, all}
  beat           jsonb not null,               -- 各档跑赢 SPY 的比例 {S, A, B, C, D, all}
  spy_ret        double precision,
  data_version   text,
  computed_at    timestamptz not null default now(),
  primary key (product, model_version, as_of, horizon)
);
