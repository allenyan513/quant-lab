-- qclab's first schema (docs/grades_pull_service.md section 6). Migrations are only ever added, never edited.
-- job_runs is shared by every product; each product's own tables carry its prefix (grades_).

create extension if not exists btree_gist;      -- for the no-overlap rules on role assignments

-- Every run of every product, failed ones included. A published run carries published_seq (the feed's cursor) and
-- is never changed afterwards: one published run per (product, as_of, model_version).
create sequence job_runs_published_seq;

create table job_runs (
  run_id         uuid primary key,
  product        text not null,                                   -- 'grades'
  as_of          date not null,
  model_version  text not null,                                   -- as the QC project names it: v1, v1-test
  role           text not null check (role in ('primary', 'shadow', 'test')),
  status         text not null check (status in ('running', 'succeeded', 'failed', 'closed', 'conflict', 'duplicate')),
  attempt        int not null,                                    -- 1, 2, ... per (product, as_of, model_version)
  execution      text,                                            -- Cloud Run execution name
  qc_project_id  int not null,
  compile_id     text,
  backtest_id    text,
  code_hash      text,                                            -- sha256 of the cloud project's .py files
  started_at     timestamptz not null default now(),
  finished_at    timestamptz,
  error_kind     text check (error_kind in ('compile', 'node_busy', 'backtest_error', 'timeout', 'log_incomplete',
                                            'verify_mismatch', 'internal')),
  error          text,
  data_through   date,
  selected_on    date,
  universe_name  text,
  universe_size  int,
  counts         jsonb,
  schema_version int,
  payload_hash   text,                                            -- the site's hash: sha256 of canonical JSON without generated_at
  payload        json,                                            -- json, not jsonb: kept as it was built, key order included
  published_seq  bigint unique,
  published_at   timestamptz,
  check ((published_seq is null) = (published_at is null)),
  check (published_seq is null or (status = 'succeeded' and payload is not null))
);
create unique index job_runs_one_published on job_runs (product, as_of, model_version) where published_seq is not null;
create index job_runs_by_day on job_runs (product, as_of, model_version, started_at);

-- Grades: the models the QC project 04_stock_grades can run, and which of them is primary or shadow on each day.
create table grades_models (
  model_version  text primary key,                                -- v1
  qc_model       text not null,                                   -- the project's `model` parameter: 1
  schema_version int not null,
  universe       text not null,                                   -- the project's `universe` parameter: qc
  description    text not null,
  created_at     timestamptz not null default now()
);

-- effective_to is inclusive; null = still in force. One primary per day; a model holds at most one role per day.
create table grades_role_assignments (
  id             bigserial primary key,
  role           text not null check (role in ('primary', 'shadow')),
  model_version  text not null references grades_models,
  effective_from date not null,
  effective_to   date,
  set_at         timestamptz not null default now(),
  set_by         text not null,
  note           text not null default '',
  check (effective_to is null or effective_to >= effective_from),
  exclude using gist (role with =, daterange(effective_from, effective_to, '[]') with &&) where (role = 'primary'),
  exclude using gist (model_version with =, daterange(effective_from, effective_to, '[]') with &&)
);

-- The rows of published grades runs only, for queries by ticker. The payload in job_runs stays the record.
create table grades_rows (
  as_of          date not null,
  model_version  text not null,
  ticker         text not null,                                   -- QC's spelling (BRK.B)
  rank           int,
  percentile     numeric(4, 1),
  grade          char(1),
  reason         text,
  primary key (as_of, model_version, ticker)
);
create index grades_rows_by_ticker on grades_rows (ticker, as_of);

-- Database roles are made by hand once per database (deploy/README.md): migrations run as qclab_writer, which then owns
-- the tables; qclab_reader may only select, on these tables and on every table qclab_writer creates later.
do $$
begin
  if exists (select 1 from pg_roles where rolname = 'qclab_reader') then
    grant select on job_runs, grades_models, grades_role_assignments, grades_rows to qclab_reader;
    if current_user = 'qclab_writer' then
      alter default privileges grant select on tables to qclab_reader;
    end if;
  end if;
end $$;
