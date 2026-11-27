-- 041: drop what is left of the grading that moved to sweetvaluelab.com on 2026-11-27 (allenyan513/quant-trading#1130).
-- The website reads the daily result files (results/<strategy>/<date>.json) through /files and never read these tables.
-- Nothing has written them since #251.

drop table grades_rows, grades_role_assignments, grades_models, version_scores, company_snapshots;

-- job_runs keeps only the platform's own steps: data, features and one product per live strategy.
-- grades / grades_short were the published grade runs (their payloads are in the website's database); datasets is from
-- the QuantConnect era (2026-11-01).
delete from job_runs where product in ('grades', 'grades_short', 'datasets');

drop index job_runs_one_published;              -- also goes with published_seq; named here so it reads in order
alter table job_runs
  drop column payload,
  drop column payload_hash,
  drop column published_seq,
  drop column published_at,
  drop column schema_version,
  drop column universe_name,
  drop column universe_size,
  drop column counts,
  drop column selected_on,
  drop column qc_project_id,
  drop column compile_id,
  drop column backtest_id,
  drop column code_hash;
drop sequence job_runs_published_seq;

-- Only what the pipeline writes now (quantlab/jobs/daily.py).
alter table job_runs drop constraint job_runs_status_check;
alter table job_runs add constraint job_runs_status_check check (status in ('running', 'succeeded', 'failed'));
alter table job_runs drop constraint job_runs_error_kind_check;
alter table job_runs add constraint job_runs_error_kind_check check (error_kind in (
  'data_not_ready', 'data_check_failed', 'fmp_error', 'model_error', 'internal'));
