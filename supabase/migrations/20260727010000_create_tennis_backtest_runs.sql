-- T3-1: reproducible tennis backtest run ledger (binary match winner).
-- Mirrors MLS backtest_runs with tennis-prefixed naming.

create table public.tennis_backtest_runs (
  id uuid primary key default gen_random_uuid(),
  run_key text not null,
  model_version text not null,
  feature_set_version text,
  ratings_model_version text,
  fold_config jsonb not null,
  metrics jsonb not null,
  predictions_summary jsonb,
  notes text,
  created_at timestamptz not null default timezone('utc', now()),
  constraint tennis_backtest_runs_run_key_nonempty check (
    char_length(btrim(run_key)) > 0
  ),
  constraint tennis_backtest_runs_model_version_nonempty check (
    char_length(btrim(model_version)) > 0
  ),
  constraint tennis_backtest_runs_run_key_unique unique (run_key)
);

create index tennis_backtest_runs_model_version_idx
  on public.tennis_backtest_runs (model_version);
create index tennis_backtest_runs_created_at_idx
  on public.tennis_backtest_runs (created_at);

alter table public.tennis_backtest_runs enable row level security;

-- Server-side secret-key clients own these writes. No browser role has access.
revoke all on table public.tennis_backtest_runs from anon, authenticated;

-- Append-only ledger: runs are inserted and read, never mutated in place.
grant select, insert on table public.tennis_backtest_runs to service_role;
