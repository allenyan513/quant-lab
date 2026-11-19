-- 030：数据质量（契约 K14 的 M1 号段）。
-- data_checks   每次更新跑的检查结果（数据页显示）
-- data_reviews  可疑市值和价格的人工判决（读数据时剔除判为"错"的值）
-- data_issues   证券对照的复核队列（新证券、推断的改代码、退市……）
create table data_checks (
  id           bigserial primary key,
  day          date not null,                        -- 更新到的交易日
  data_version text,                                 -- 提交成功才有
  name         text not null,
  level        text not null check (level in ('block', 'warn')),
  ok           boolean not null,
  detail       text not null,
  checked_at   timestamptz not null default now()
);
create index data_checks_by_day on data_checks (day desc, name);

create table data_reviews (
  kind        text not null check (kind in ('cap', 'price')),
  sid         int not null,
  day         date not null,
  verdict     text not null check (verdict in ('real', 'wrong')),
  set_by      text not null,
  note        text not null default '',
  set_at      timestamptz not null default now(),
  primary key (kind, sid, day)
);

create table data_issues (
  id          bigserial primary key,
  kind        text not null,                         -- new_security / symbol_change_inferred / delisted / ...
  sid         int,
  detail      jsonb not null,
  status      text not null default 'open' check (status in ('open', 'resolved', 'ignored')),
  created_at  timestamptz not null default now(),
  resolved_at timestamptz,
  resolved_by text
);
create index data_issues_open on data_issues (status, created_at desc);
