-- Laptops write cloud strategies too (Allen 2026-11-29): ./scripts/dev.sh connects as the member account, and creating or saving a cloud strategy
-- inserts a version into strategy_code (quantlab/engine/cloud.py). Insert only: a saved version is never changed or deleted.
-- Known trade-off: with the member password one can insert a version into anyone's cloud strategy by hand, past the site's "only the author
-- saves" check; that version then runs on the runner (in its credential-free child process).
do $$ begin
  if exists (select from pg_roles where rolname = 'qclab_member') then
    grant insert on strategy_code to qclab_member;
  end if;
end $$;
