-- 010：评级有了第二个产品（短期 grades_short）。模型和角色各加 product 列，旧行都是长期评级 grades。
-- "每天只有一个主模型"改成"每个产品每天只有一个主模型"。
-- 只加列、换约束：不认识 product 列的旧版服务照常能读写，接管线上时把流量切回旧版本也没问题。
alter table grades_models add column product text not null default 'grades';
alter table grades_models add column model_file text;              -- quantlab/models/ 下的模块名，例如 long_v5
alter table grades_models alter column qc_model drop not null;     -- QC 时期的参数，新模型不填

alter table grades_role_assignments add column product text not null default 'grades';

-- 旧的两个排他约束建表时没有起名，按类型找出来删掉，再按新规则建
do $$
declare c text;
begin
  for c in select conname from pg_constraint
           where conrelid = 'grades_role_assignments'::regclass and contype = 'x' loop
    execute format('alter table grades_role_assignments drop constraint %I', c);
  end loop;
end $$;

alter table grades_role_assignments add constraint grades_one_primary_per_product
  exclude using gist (product with =, daterange(effective_from, effective_to, '[]') with &&) where (role = 'primary');
alter table grades_role_assignments add constraint grades_one_role_per_model
  exclude using gist (model_version with =, daterange(effective_from, effective_to, '[]') with &&);
