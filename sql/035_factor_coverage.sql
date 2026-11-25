-- 因子的覆盖率：某个评级日（grid = M 是月度的那一行）股票池里每个因子不为空的比例（%），jsonb {因子: 覆盖率}。
-- 为什么：后台因子库页现算要读因子表，冷的实例会先从桶里下载一整年的因子表（约 220 MB），一打开要半分钟。
-- 每日流水线建完因子表就算好存进来，后台直接读最新的一行；按日子留着，以后可以画覆盖率随时间的变化。
create table factor_coverage (
  date        date not null,
  grid        text not null check (grid in ('M', 'D')),
  coverage    jsonb not null,
  computed_at timestamptz not null default now(),
  primary key (date, grid)
);
