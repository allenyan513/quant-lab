-- When a published run was sent to the site's POST /ingest/grades (null = not yet; the next tick tries again).
alter table job_runs add column pushed_at timestamptz;
