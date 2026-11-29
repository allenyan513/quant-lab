-- Cloud backtests (2026-11-28): a lab member presses "Run backtest" on a strategy's page; the run is queued here (status 'queued', place 'cloud'),
-- the runner service (quantlab/runner/) claims it, writes its progress while it runs, and finishes it like a laptop backtest.
alter table experiments add column requested_by text;   -- who pressed Run backtest (the member's email); null for a run from a laptop (ql backtest)
alter table experiments add column progress jsonb;      -- written by the runner while it runs: {"day": "2017-03-01", "done": 1820, "total": 4230}

-- The runner connects as the member account: it moves a queued row to running and writes progress (both updates).
do $$ begin
  if exists (select from pg_roles where rolname = 'qclab_member') then
    grant insert, update on experiments to qclab_member;
  end if;
end $$;
