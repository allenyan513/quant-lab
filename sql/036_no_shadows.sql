-- 不再有影子（Allen 2026-11-25）：一个策略只有一个当前版本，发布就是换版本。
-- 还开着的影子记录在迁移这天（纽约）的前一天结束；老记录留着当历史。以后只写 role = 'primary'（admin.release）。
update grades_role_assignments
   set effective_to = greatest(effective_from, (now() at time zone 'America/New_York')::date - 1)
 where role = 'shadow' and effective_to is null;
