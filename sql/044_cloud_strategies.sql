-- Cloud strategies (2026-11-29): a member creates a strategy on the site, edits its files there and runs backtests of it. Its code lives in
-- this database, one row per saved version (the whole folder); git strategies (strategies/<name>/ on main) are unchanged.
-- Names are shared with git strategies: one strategy_registry, so a cloud strategy and a git strategy can never have the same name.
alter table strategy_registry add column source text not null default 'git' check (source in ('git', 'cloud'));

create table strategy_code (
  name      text not null references strategy_registry (name),
  version   int  not null check (version > 0),       -- 1, 2, 3 ...: every Save that changes something adds one
  files     jsonb not null,                           -- {"main.py": "...", "signals.py": "...", "config.json": "..."}: the whole folder
  changed   text[] not null default '{}',             -- what this version changed against the previous one: "main.py", "+signals.py" (added), "-old.py" (removed)
  saved_by  text not null,                            -- the member's email (or name)
  saved_at  timestamptz not null default now(),
  primary key (name, version)
);

-- The version of a cloud strategy a backtest ran (null for a git strategy: its code is code_version, the commit)
alter table experiments add column strategy_version int;
