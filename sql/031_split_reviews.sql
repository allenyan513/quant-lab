-- 拆股也走人工复核：data_reviews 的 kind 加上 'split'。
-- 判决的 day 是拆股日。不论判真判假，判过的拆股阻断级检查 splits.consistent 不再拦（数据本身不改）。
alter table data_reviews drop constraint data_reviews_kind_check;
alter table data_reviews add constraint data_reviews_kind_check check (kind in ('cap', 'price', 'split'));
