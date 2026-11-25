-- 实验室成员：谁能进线上后台（Allen 2026-11-25）。账号和 sweetvaluelab.com 共用（Neon Auth，谷歌登录），
-- 这张表只管"能不能进实验室、是什么角色"：第一次进来要填邀请码，填对了才加进来（quantlab/api/identity.py）。
create table lab_members (
  user_id       text primary key,                 -- Neon Auth 的用户 id（JWT 的 sub）
  email         text,
  name          text,
  role          text not null default 'member' check (role in ('admin', 'member')),   -- admin 能做后台的写操作
  disabled      boolean not null default false,   -- 停用：JWT 再有效也进不来
  joined_at     timestamptz not null default now(),
  last_seen_at  timestamptz
);
