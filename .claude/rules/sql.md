---
paths:
  - "sql/**"
---

# Database migrations: `sql/`

For people: `docs/how-it-works/10-shipping-a-change.md`. The database is the `qclab` database on Neon (outside readers don't read it; they read the result files through `/files`). Migrations are run by `migrate` in `quantlab/core/db.py`, **by hand, never when the service starts** (2026-11-27, as in quant-trading):
Allen runs `QUANTLAB_ENV_FILE=~/.config/quantlab/prod.env uv run ql admin db migrate` before merging the release that carries a migration (`ql admin db status` shows what hasn't run).
Migrations only add, so the old code keeps working on the migrated database. If one is forgotten, the nightly deadline check (`jobs/watchdog.py`) fails and the Cloud Monitoring alert "quant-lab: pipeline alert" emails.

- **Only add new files; never change a single character of an existing migration file**, not even a typo. To change a table, add another migration.
- **Number on from the current highest**: look at the highest number in `sql/` and add one. No number ranges.
- **A migration that loses data** (drops a table or a column, `delete from`, `truncate`) carries a comment line `-- Irreversible: what is lost`, repeated under Risk.
- `scripts/check_files.py` checks these from the git diff (in `check.sh`, and in CI against `main`): existing files unchanged, the numbers, the guarded grant, the Irreversible line.
- Don't renumber existing files either: the production database's `schema_migrations` records which ones ran by number, and renumbering makes them run again.
- **The teammate account `qclab_member`**: new tables are readable automatically (default privileges). Tables teammates must write get their own grant in the migration, and it must also run in the tests' temporary database
  (which has no such role): `do $$ begin if exists (select from pg_roles where rolname = 'qclab_member') then grant insert on … to qclab_member; end if; end $$;`
  For tables teammates shouldn't see, such as the member list, the migration does `revoke all on … from qclab_member`.
- New tables and columns are spelled out under "Risk" in the PR description; changing what an existing column means, dropping a column or a table: write it out separately, and Allen reviews it before merging.
- The grade tables, the grade runs in `job_runs` and its publish and QuantConnect columns were dropped by `041_drop_grades.sql`
  after the grading was removed from the platform (2026-11-27). The migrations before 041 still mention them; that is history.
- Tests that use the database: if `QUANTLAB_TEST_DATABASE_URL` is set they use it, otherwise they start a temporary one with the local `initdb`, and all migrations run.
