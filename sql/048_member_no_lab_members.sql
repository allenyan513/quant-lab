-- Teammates (qclab_member) must not read the member list (emails, roles). Until now the revoke was done by hand on the
-- production database (2026-11-25) and only the tests did it in code; a database rebuilt from sql/ would have let
-- members read lab_members through the default select grant. Idempotent: revoking what isn't granted is a no-op.
do $$ begin
  if exists (select from pg_roles where rolname = 'qclab_member') then
    revoke all on lab_members from qclab_member;
  end if;
end $$;
