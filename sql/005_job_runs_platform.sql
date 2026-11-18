-- 005：平台自己算评级，不再经过 QuantConnect。
-- job_runs 不再强制要 QC 的项目号；加上可追溯的两列（代码版本、数据版本）；加上新的失败种类。
-- 旧记录不动：它们的 qc_project_id 等列照旧，新加的两列为空。
alter table job_runs alter column qc_project_id drop not null;
alter table job_runs add column code_version text;      -- git 提交号
alter table job_runs add column data_version text;      -- 数据仓库的清单名（docs/ARCHITECTURE.md 4.2）

alter table job_runs drop constraint job_runs_error_kind_check;
alter table job_runs add constraint job_runs_error_kind_check check (error_kind in (
  -- QC 时期的（旧记录里有）
  'compile', 'node_busy', 'backtest_error', 'timeout', 'log_incomplete', 'verify_mismatch', 'internal', 'data_not_ready',
  -- 平台的
  'fmp_error', 'data_check_failed', 'model_error', 'validate_failed'));
