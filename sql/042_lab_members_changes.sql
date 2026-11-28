-- 042: who last changed a member's role or disabled flag, and when (the dashboard's Users page, 2026-11-28).
-- Written by PATCH /api/lab/users/<id> (quantlab/api/identity.py); empty for rows nobody has changed.
alter table lab_members
  add column updated_at timestamptz,
  add column updated_by text;              -- the admin's email, or "master token"
