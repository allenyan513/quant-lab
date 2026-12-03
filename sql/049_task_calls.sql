-- Every call to a scheduled task (2026-12-03): Cloud Scheduler's and the owner's (ql job start), including the ones that found nothing
-- to do and every watchdog check, which leave no job_runs record. System > Pipeline draws each night's calls from it; a call the
-- schedule expected that has no row here shows as "no call received". Written by quantlab/core/task_calls.py, only from /tasks/*.
create table task_calls (
  call_id     uuid primary key,
  task        text not null check (task in ('daily', 'watchdog')),
  source      text not null check (source in ('scheduler', 'manual')),
  called_at   timestamptz not null default now(),
  as_of       date,                -- the as_of the call asked for (null = the default day)
  state       text not null,       -- running, then: started | done | busy | waiting | failed | error (daily); ok | problems | error (watchdog)
  http_status int,
  finished_at timestamptz,
  detail      jsonb                -- daily: {"steps": [...], "data_day": ...}; watchdog: {"problems": [...]}; error: {"error": "..."}
);
create index task_calls_called_at on task_calls (called_at desc);
