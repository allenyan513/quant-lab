-- One word for computed inputs (Allen 2026-12-01): the code says feature, not factor (quantlab/features/, /api/features), so
-- factor_coverage (035) becomes feature_coverage. Same columns, same rows, same grants.
-- The view keeps the old name working for the code still running while this migration is run before the release (it reads and
-- upserts factor_coverage; a one-table view takes inserts and on conflict). Drop it in a later migration once the release is live.
alter table factor_coverage rename to feature_coverage;
create view factor_coverage as select * from feature_coverage;
