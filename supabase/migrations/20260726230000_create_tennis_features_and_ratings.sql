-- T2-1: leakage-safe, versioned pre-match tennis features and chronological
-- career Elo state. Separate from MLS soccer features / ratings_state tables.

create table public.tennis_features (
  id uuid primary key default gen_random_uuid(),
  match_id uuid not null references public.tennis_matches (id) on delete cascade,
  feature_set_version text not null,
  as_of_at timestamptz not null,
  generated_at timestamptz not null,
  max_source_start_at timestamptz,
  surface text,
  player_a_rank integer,
  player_b_rank integer,
  ranking_gap integer,
  player_a_rest_days double precision,
  player_b_rest_days double precision,
  player_a_recent_win_rate double precision not null,
  player_b_recent_win_rate double precision not null,
  player_a_h2h_wins double precision not null,
  player_b_h2h_wins double precision not null,
  player_a_h2h_win_rate double precision not null,
  player_b_h2h_win_rate double precision not null,
  player_a_set_win_rate double precision not null,
  player_b_set_win_rate double precision not null,
  created_at timestamptz not null default timezone('utc', now()),
  constraint tennis_features_version_nonempty check (
    char_length(btrim(feature_set_version)) > 0
  ),
  constraint tennis_features_pre_start_cutoff check (
    max_source_start_at is null or max_source_start_at < as_of_at
  ),
  constraint tennis_features_match_version_asof_unique unique (
    match_id, feature_set_version, as_of_at
  )
);

create table public.tennis_ratings_state (
  id uuid primary key default gen_random_uuid(),
  player_id uuid not null references public.tennis_players (id) on delete cascade,
  as_of_at timestamptz not null,
  model_version text not null,
  rating double precision not null,
  state_payload jsonb not null default '{}'::jsonb,
  source_match_id uuid references public.tennis_matches (id) on delete set null,
  created_at timestamptz not null default timezone('utc', now()),
  constraint tennis_ratings_state_version_nonempty check (
    char_length(btrim(model_version)) > 0
  ),
  constraint tennis_ratings_state_player_asof_model_unique unique (
    player_id, as_of_at, model_version
  )
);

create index tennis_features_match_id_idx on public.tennis_features (match_id);
create index tennis_features_as_of_at_idx on public.tennis_features (as_of_at);
create index tennis_ratings_state_player_asof_idx
  on public.tennis_ratings_state (player_id, as_of_at);
create index tennis_ratings_state_source_match_idx
  on public.tennis_ratings_state (source_match_id);

alter table public.tennis_features enable row level security;
alter table public.tennis_ratings_state enable row level security;

-- Server-side secret-key clients own these writes. No browser role has access.
revoke all on table public.tennis_features from anon, authenticated;
revoke all on table public.tennis_ratings_state from anon, authenticated;

grant select, insert, update, delete on table
  public.tennis_features,
  public.tennis_ratings_state
to service_role;
