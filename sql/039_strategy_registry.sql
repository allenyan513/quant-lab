-- 策略登记（2026-11-26）：写策略先注册，后台左边列出所有人的策略（#235）。ql new <名字> 写这里，再在本机生成 strategies/<名字>/。
-- 代码在各人的分支上、不一定合进 main，所以登记放在库里：注册完线上和本机的后台马上都看得到。
-- 这个策略的每一次回测还在 experiments 里（kind = 'backtest'，name = 策略名）。
create table strategy_registry (
  name         text primary key check (name ~ '^[a-z][a-z0-9_]{0,62}$'),   -- 和 strategies/<名字>/ 一样
  title        text not null,                                              -- 后台里显示的名字，中文可以
  description  text not null default '',                                   -- 一句话：想赚什么钱
  owner        text not null,                                              -- 作者：git config user.name
  owner_email  text,                                                       -- git config user.email
  created_at   timestamptz not null default now()
);

-- 队员账号（qclab_member）能注册；测试的临时库里没有这个角色，所以先看有没有
do $$ begin
  if exists (select from pg_roles where rolname = 'qclab_member') then
    grant insert on strategy_registry to qclab_member;
  end if;
end $$;
