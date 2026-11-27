---
paths:
  - "sql/**"
---

# Database migrations: `sql/`

The database is the `qclab` database on Neon, and the website reads it too. Migrations are run by `migrate` in `quantlab/core/db.py` when the service starts.

- **Only add new files; never change a single character of an existing migration file**, not even a typo. To change a table, add another migration.
- **Number on from the current highest**: look at the highest number in `sql/` and add one. No number ranges.
- Don't renumber existing files either: the production database's `schema_migrations` records which ones ran by number, and renumbering makes them run again.
- **The teammate account `qclab_member`**: new tables are readable automatically (default privileges). Tables teammates must write get their own grant in the migration, and it must also run in the tests' temporary database
  (which has no such role): `do $$ begin if exists (select from pg_roles where rolname = 'qclab_member') then grant insert on … to qclab_member; end if; end $$;`
  For tables teammates shouldn't see, such as the member list, the migration does `revoke all on … from qclab_member`.
- New tables and columns are spelled out under "Risk" in the PR description; changing what an existing column means, dropping a column or a table: write it out separately, and Allen reviews it before merging.
- The grade tables (`grades_*`, `version_scores`, `company_snapshots`, the publish columns of `job_runs`) are left over from the grading that moved to
  sweetvaluelab (2026-11-27): no code writes them any more. Dropping them is its own migration, reviewed by Allen.
- Tests that use the database: if `QUANTLAB_TEST_DATABASE_URL` is set they use it, otherwise they start a temporary one with the local `initdb`, and all migrations run.
