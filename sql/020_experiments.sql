-- 020：实验登记（契约 K14，M2）。一行 = 一次回测、一次研究或一次实盘运行，对应 <data_root>/runs/<run_id>/。
-- 读写函数在 quantlab/research/experiments.py。
create table experiments (
  run_id        text primary key,                   -- 契约 K12 的 run_id
  kind          text not null check (kind in ('backtest', 'study', 'live')),
  name          text not null,                      -- 策略名或研究名
  params        jsonb not null default '{}',
  code_version  text not null,
  data_version  text,
  place         text not null check (place in ('local', 'cloud')),
  status        text not null check (status in ('queued', 'running', 'completed', 'failed')),
  execution     text,                               -- 云上的执行名
  summary       jsonb,                              -- evaluation.json 的 summary，或研究自己的主要数字
  error         text,
  started_at    timestamptz not null default now(),
  finished_at   timestamptz
);
create index experiments_by_name on experiments (name, started_at desc);
