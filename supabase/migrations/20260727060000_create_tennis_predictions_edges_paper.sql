-- T-M5: tennis-prefixed predictions, edge observations, and paper ledger.
-- Binary contract_outcome is player_a | player_b (never soccer 1X2).
-- FK targets tennis_matches / tennis_market_snapshots / tennis_predictions only.
-- Service-role only; no live order tables.

create table public.tennis_predictions (
  id uuid primary key default gen_random_uuid(),
  match_id uuid not null references public.tennis_matches (id) on delete cascade,
  model_version text not null,
  predicted_at timestamptz not null,
  kickoff_at timestamptz not null,
  p_player_a double precision not null,
  p_player_b double precision not null,
  uncertainty_player_a double precision,
  uncertainty_player_b double precision,
  fold_key text,
  fold_index integer,
  feature_set_version text,
  source_run_key text,
  created_at timestamptz not null default timezone('utc', now()),
  constraint tennis_predictions_version_nonempty check (
    char_length(btrim(model_version)) > 0
  ),
  constraint tennis_predictions_probs_valid check (
    p_player_a >= 0 and p_player_b >= 0
    and abs((p_player_a + p_player_b) - 1.0) < 1e-6
  ),
  constraint tennis_predictions_pre_kickoff check (predicted_at < kickoff_at),
  constraint tennis_predictions_match_version_asof_unique unique (
    match_id, model_version, predicted_at
  )
);

create index tennis_predictions_match_predicted_idx
  on public.tennis_predictions (match_id, predicted_at);
create index tennis_predictions_model_version_idx
  on public.tennis_predictions (model_version);
create index tennis_predictions_kickoff_idx
  on public.tennis_predictions (kickoff_at);

create table public.tennis_edge_observations (
  id uuid primary key default gen_random_uuid(),
  match_id uuid not null references public.tennis_matches (id) on delete cascade,
  market_ticker text not null,
  contract_outcome text not null,
  observed_at timestamptz not null,
  kickoff_at timestamptz not null,
  model_version text not null,
  model_probability double precision not null,
  model_lower_bound double precision not null,
  uncertainty double precision not null,
  quote_price numeric(12, 6) not null,
  quote_side text not null,
  taker_fee numeric(12, 6) not null,
  break_even_probability numeric(12, 6) not null,
  edge double precision not null,
  conservative_edge double precision not null,
  snapshot_id uuid references public.tennis_market_snapshots (id) on delete set null,
  prediction_id uuid references public.tennis_predictions (id) on delete set null,
  raw_payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default timezone('utc', now()),
  constraint tennis_edge_observations_outcome_valid check (
    contract_outcome in ('player_a', 'player_b')
  ),
  constraint tennis_edge_observations_quote_side_valid check (
    quote_side in ('yes_ask', 'yes_ask_close', 'price_close')
  ),
  constraint tennis_edge_observations_pre_kickoff check (observed_at < kickoff_at),
  constraint tennis_edge_observations_probs_unit check (
    model_probability >= 0 and model_probability <= 1
    and model_lower_bound >= 0 and model_lower_bound <= 1
    and break_even_probability >= 0 and break_even_probability <= 1
  ),
  constraint tennis_edge_observations_unique_point unique (
    match_id, market_ticker, model_version, observed_at
  )
);

create index tennis_edge_observations_match_observed_idx
  on public.tennis_edge_observations (match_id, observed_at);
create index tennis_edge_observations_ticker_observed_idx
  on public.tennis_edge_observations (market_ticker, observed_at);
create index tennis_edge_observations_model_idx
  on public.tennis_edge_observations (model_version);

create table public.tennis_paper_trades (
  id uuid primary key default gen_random_uuid(),
  trade_key text not null,
  match_id uuid not null references public.tennis_matches (id) on delete cascade,
  market_ticker text not null,
  contract_outcome text not null,
  model_version text not null,
  side text not null,
  contracts integer not null,
  entry_observed_at timestamptz not null,
  entry_price numeric(12, 6) not null,
  entry_fee numeric(12, 6) not null,
  entry_break_even numeric(12, 6) not null,
  entry_model_probability double precision not null,
  entry_conservative_edge double precision not null,
  exit_observed_at timestamptz,
  exit_price numeric(12, 6),
  exit_fee numeric(12, 6),
  exit_reason text,
  settled_at timestamptz,
  settlement_outcome text,
  realized_pnl numeric(14, 6),
  held_to_settlement_pnl numeric(14, 6),
  status text not null,
  policy_payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default timezone('utc', now()),
  constraint tennis_paper_trades_trade_key_nonempty check (
    char_length(btrim(trade_key)) > 0
  ),
  constraint tennis_paper_trades_outcome_valid check (
    contract_outcome in ('player_a', 'player_b')
  ),
  constraint tennis_paper_trades_side_valid check (side = 'buy_yes'),
  constraint tennis_paper_trades_contracts_positive check (contracts >= 1),
  constraint tennis_paper_trades_status_valid check (
    status in ('open', 'exited', 'settled', 'rejected')
  ),
  constraint tennis_paper_trades_settlement_outcome_valid check (
    settlement_outcome is null
    or settlement_outcome in ('player_a', 'player_b')
  ),
  constraint tennis_paper_trades_trade_key_unique unique (trade_key)
);

create index tennis_paper_trades_match_idx on public.tennis_paper_trades (match_id);
create index tennis_paper_trades_status_idx on public.tennis_paper_trades (status);
create index tennis_paper_trades_created_at_idx on public.tennis_paper_trades (created_at);

create table public.tennis_paper_fills (
  id uuid primary key default gen_random_uuid(),
  trade_key text not null references public.tennis_paper_trades (trade_key),
  fill_key text not null,
  fill_role text not null,
  observed_at timestamptz not null,
  price numeric(12, 6) not null,
  fee numeric(12, 6) not null,
  contracts integer not null,
  accepted boolean not null,
  rejection_reason text,
  quote_payload jsonb not null default '{}'::jsonb,
  created_at timestamptz not null default timezone('utc', now()),
  constraint tennis_paper_fills_role_valid check (
    fill_role in ('entry', 'exit', 'settlement')
  ),
  constraint tennis_paper_fills_contracts_positive check (contracts >= 1),
  constraint tennis_paper_fills_fill_key_unique unique (fill_key)
);

create index tennis_paper_fills_trade_key_idx on public.tennis_paper_fills (trade_key);
create index tennis_paper_fills_observed_at_idx on public.tennis_paper_fills (observed_at);

alter table public.tennis_predictions enable row level security;
alter table public.tennis_edge_observations enable row level security;
alter table public.tennis_paper_trades enable row level security;
alter table public.tennis_paper_fills enable row level security;

revoke all on table public.tennis_predictions from anon, authenticated;
revoke all on table public.tennis_edge_observations from anon, authenticated;
revoke all on table public.tennis_paper_trades from anon, authenticated;
revoke all on table public.tennis_paper_fills from anon, authenticated;

grant select, insert, update on table public.tennis_predictions to service_role;
grant select, insert on table public.tennis_edge_observations to service_role;
grant select, insert on table public.tennis_paper_trades to service_role;
grant select, insert on table public.tennis_paper_fills to service_role;
