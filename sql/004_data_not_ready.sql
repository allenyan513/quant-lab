-- Evening runs (2026-11-01): a backtest that ran before QC had the previous trading day's close is recorded as
-- failed / data_not_ready and never published; the next tick tries again.
alter table job_runs drop constraint job_runs_error_kind_check;
alter table job_runs add constraint job_runs_error_kind_check check (error_kind in (
  'compile', 'node_busy', 'backtest_error', 'timeout', 'log_incomplete', 'verify_mismatch', 'internal', 'data_not_ready'));
