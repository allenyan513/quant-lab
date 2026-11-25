-- 后台复核页的可疑值（cap、price），流水线更新完数据就算好存在这里，页面直接读。
-- 为什么：新实例第一次现算，要先从桶里下载价格、市值、财报的全部年份（约 530 MB），一次 13 秒多。
-- 每种一行，下次算好就覆盖。data_key 是价格、市值、拆股、财报这几张表的文件指纹（data.quality.flags_key）：
-- 对不上（数据又更新了、回滚了）就当没算过，页面现算一次再存进来。
-- flags 是 data.quality.flags 的结果（判决之前的），判决在读的时候再过滤。since：只算了这一天以后的。
create table data_flags (
  kind        text primary key check (kind in ('cap', 'price')),
  data_key    text not null,
  since       date,
  flags       jsonb not null,
  computed_at timestamptz not null default now()
);
