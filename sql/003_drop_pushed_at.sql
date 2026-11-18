-- The site pulls (GET /v1/feed) since 2026-11-01; qclab no longer pushes, so pushed_at (002) goes.
alter table job_runs drop column pushed_at;
