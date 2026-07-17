-- M2: leakage-safe, versioned pre-game features and chronological ratings.
-- Owner-pulled-forward market history stores Kalshi candlesticks; Bzzoiro
-- remains the source of truth for match results.

create table public.features (
  id uuid primary key default gen_random_uuid(),
  match_id uuid not null references public.matches (id) on delete cascade,
  feature_set_version text not null,
  as_of_at timestamptz not null,
  generated_at timestamptz not null,
  max_source_kickoff_at timestamptz,
  home_rest_days double precision,
  away_rest_days double precision,
  home_recent_points_per_game double precision not null,
  away_recent_points_per_game double precision not null,
  home_recent_goals_for_per_game double precision not null,
  away_recent_goals_for_per_game double precision not null,
  home_recent_goals_against_per_game double precision not null,
  away_recent_goals_against_per_game double precision not null,
  home_home_points_per_game double precision not null,
  away_away_points_per_game double precision not null,
  home_h2h_points_per_game double precision not null,
  away_h2h_points_per_game double precision not null,
  home_season_phase double precision not null,
  away_season_phase double precision not null,
  created_at timestamptz not null default timezone('utc', now()),
  constraint features_version_nonempty check (
    char_length(btrim(feature_set_version)) > 0
  ),
  constraint features_pre_kickoff_cutoff check (
    max_source_kickoff_at is null or max_source_kickoff_at < as_of_at
  ),
  constraint features_match_version_asof_unique unique (
    match_id, feature_set_version, as_of_at
  )
);

create table public.ratings_state (
  id uuid primary key default gen_random_uuid(),
  team_id uuid not null references public.teams (id) on delete cascade,
  as_of_at timestamptz not null,
  model_version text not null,
  rating double precision not null,
  state_payload jsonb not null default '{}'::jsonb,
  source_match_id uuid references public.matches (id) on delete set null,
  created_at timestamptz not null default timezone('utc', now()),
  constraint ratings_state_version_nonempty check (
    char_length(btrim(model_version)) > 0
  ),
  constraint ratings_state_team_asof_model_unique unique (
    team_id, as_of_at, model_version
  )
);

create table public.market_match_mappings (
  market_ticker text primary key,
  series_ticker text,
  match_id uuid references public.matches (id) on delete set null,
  mapping_status text not null,
  contract_type text,
  candidate_match_ids uuid[] not null default '{}',
  mapping_note text,
  created_at timestamptz not null default timezone('utc', now()),
  updated_at timestamptz not null default timezone('utc', now()),
  constraint market_mapping_ticker_nonempty check (
    char_length(btrim(market_ticker)) > 0
  ),
  constraint market_mapping_status_valid check (
    mapping_status in ('mapped', 'unmapped', 'ambiguous')
  ),
  constraint market_mapping_match_consistent check (
    (mapping_status = 'mapped' and match_id is not null)
    or (mapping_status <> 'mapped' and match_id is null)
  )
);

create table public.market_snapshots (
  id uuid primary key default gen_random_uuid(),
  source_provider text not null default 'kalshi',
  market_ticker text not null,
  match_id uuid references public.matches (id) on delete set null,
  observed_at timestamptz not null,
  period_start_at timestamptz not null,
  period_end_at timestamptz not null,
  interval_minutes integer not null,
  yes_bid_close numeric(12, 6),
  yes_ask_close numeric(12, 6),
  price_open numeric(12, 6),
  price_high numeric(12, 6),
  price_low numeric(12, 6),
  price_close numeric(12, 6),
  price_mean numeric(12, 6),
  volume numeric(20, 2) not null,
  open_interest numeric(20, 2) not null,
  raw_payload jsonb not null,
  created_at timestamptz not null default timezone('utc', now()),
  constraint market_snapshots_provider_nonempty check (
    char_length(btrim(source_provider)) > 0
  ),
  constraint market_snapshots_ticker_nonempty check (
    char_length(btrim(market_ticker)) > 0
  ),
  constraint market_snapshots_interval_valid check (
    interval_minutes in (1, 60, 1440)
  ),
  constraint market_snapshots_period_valid check (
    period_start_at < period_end_at and observed_at = period_end_at
  ),
  constraint market_snapshots_source_period_unique unique (
    source_provider, market_ticker, period_end_at, interval_minutes
  )
);

create index features_match_id_idx on public.features (match_id);
create index features_as_of_at_idx on public.features (as_of_at);
create index ratings_state_team_asof_idx
  on public.ratings_state (team_id, as_of_at);
create index ratings_state_source_match_idx
  on public.ratings_state (source_match_id);
create index market_match_mappings_match_id_idx
  on public.market_match_mappings (match_id);
create index market_snapshots_match_observed_idx
  on public.market_snapshots (match_id, observed_at);
create index market_snapshots_ticker_observed_idx
  on public.market_snapshots (market_ticker, observed_at);

alter table public.features enable row level security;
alter table public.ratings_state enable row level security;
alter table public.market_match_mappings enable row level security;
alter table public.market_snapshots enable row level security;

-- Server-side secret-key clients own these writes. No browser role has access.
revoke all on table public.features from anon, authenticated;
revoke all on table public.ratings_state from anon, authenticated;
revoke all on table public.market_match_mappings from anon, authenticated;
revoke all on table public.market_snapshots from anon, authenticated;

-- Supabase's current secure defaults no longer auto-grant service_role.
-- Explicit server grants keep ingestion/materialization working without
-- exposing any table to browser roles.
grant select, insert, update, delete on table
  public.teams,
  public.team_aliases,
  public.matches,
  public.features,
  public.ratings_state,
  public.market_match_mappings
to service_role;
grant select, insert on table public.market_snapshots to service_role;
