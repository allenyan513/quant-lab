-- 评级表每行旁边的公司名、行业、市值（评级日开盘前能看到的值），每个评级日一行，存成 jsonb：{代码: {name, sector, market_cap}}。
-- 为什么：后台现算要读市值表，冷的实例会先从桶里下载它的全部年份（161 MB），评级日页一打开就要二三十秒。
-- 每日流水线建完因子表就算好存进来；没有的日子（以前的）后台打开时现算一次再存进来。网站不读这张表。
create table company_snapshots (
  as_of       date primary key,
  companies   jsonb not null,
  computed_at timestamptz not null default now()
);
