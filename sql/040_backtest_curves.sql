-- 回测的净值曲线（2026-11-26，#235）：ql backtest 跑完自动传上来，策略页画图、把几次叠在一起比。
-- 统计（年化、夏普……）在 experiments.summary.statistics；这里只放曲线，免得列表查询把它也拖出来。
create table backtest_curves (
  run_id      text primary key references experiments (run_id) on delete cascade,
  curve       jsonb not null,             -- {"dates": [...], "strategy": [...], "benchmark": [...]}：净值从 1 开始，最多 1,500 个点
  created_at  timestamptz not null default now()
);

do $$ begin
  if exists (select from pg_roles where rolname = 'qclab_member') then
    grant insert on backtest_curves to qclab_member;
  end if;
end $$;
