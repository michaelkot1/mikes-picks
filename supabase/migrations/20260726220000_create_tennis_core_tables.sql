-- T1-2: tennis-prefixed core tables (players, aliases, matches, rankings).
-- Separate from MLS soccer schema. Ingestion uses service_role / secret key only.

create extension if not exists pgcrypto;

create table public.tennis_players (
  id uuid primary key default gen_random_uuid(),
  canonical_name text not null,
  tour text,
  country text,
  created_at timestamptz not null default timezone('utc', now()),
  updated_at timestamptz not null default timezone('utc', now()),
  constraint tennis_players_canonical_name_nonempty
    check (char_length(btrim(canonical_name)) > 0),
  constraint tennis_players_tour_check
    check (tour is null or tour in ('ATP', 'WTA'))
);

create table public.tennis_player_aliases (
  id uuid primary key default gen_random_uuid(),
  player_id uuid not null references public.tennis_players (id) on delete restrict,
  source_provider text not null,
  external_player_id text not null,
  name text not null,
  created_at timestamptz not null default timezone('utc', now()),
  constraint tennis_player_aliases_provider_nonempty
    check (char_length(btrim(source_provider)) > 0),
  constraint tennis_player_aliases_external_id_nonempty
    check (char_length(btrim(external_player_id)) > 0),
  constraint tennis_player_aliases_name_nonempty
    check (char_length(btrim(name)) > 0),
  constraint tennis_player_aliases_provider_external_unique
    unique (source_provider, external_player_id),
  constraint tennis_player_aliases_provider_name_unique
    unique (source_provider, name)
);

create table public.tennis_matches (
  id uuid primary key default gen_random_uuid(),
  source_provider text not null,
  external_id text not null,
  season integer not null,
  scheduled_start_at timestamptz not null,
  player_a_id uuid not null references public.tennis_players (id) on delete restrict,
  player_b_id uuid not null references public.tennis_players (id) on delete restrict,
  tournament_name text,
  tournament_key text,
  tour text,
  event_type text,
  surface text,
  best_of integer,
  status text not null,
  set_scores jsonb,
  winner_player_id uuid references public.tennis_players (id) on delete restrict,
  is_retirement boolean not null default false,
  is_walkover boolean not null default false,
  created_at timestamptz not null default timezone('utc', now()),
  updated_at timestamptz not null default timezone('utc', now()),
  constraint tennis_matches_provider_nonempty
    check (char_length(btrim(source_provider)) > 0),
  constraint tennis_matches_external_id_nonempty
    check (char_length(btrim(external_id)) > 0),
  constraint tennis_matches_status_nonempty
    check (char_length(btrim(status)) > 0),
  constraint tennis_matches_season_positive check (season >= 1990),
  constraint tennis_matches_distinct_players check (player_a_id <> player_b_id),
  constraint tennis_matches_tour_check
    check (tour is null or tour in ('ATP', 'WTA')),
  constraint tennis_matches_best_of_check
    check (best_of is null or best_of in (3, 5)),
  constraint tennis_matches_provider_external_unique
    unique (source_provider, external_id)
);

create table public.tennis_rankings (
  id uuid primary key default gen_random_uuid(),
  source_provider text not null,
  as_of_date date not null,
  tour text not null,
  player_id uuid not null references public.tennis_players (id) on delete restrict,
  rank integer not null,
  points integer,
  created_at timestamptz not null default timezone('utc', now()),
  updated_at timestamptz not null default timezone('utc', now()),
  constraint tennis_rankings_provider_nonempty
    check (char_length(btrim(source_provider)) > 0),
  constraint tennis_rankings_tour_check check (tour in ('ATP', 'WTA')),
  constraint tennis_rankings_rank_positive check (rank >= 1),
  constraint tennis_rankings_points_nonnegative
    check (points is null or points >= 0),
  constraint tennis_rankings_provider_asof_tour_player_unique
    unique (source_provider, as_of_date, tour, player_id)
);

create index tennis_matches_scheduled_start_at_idx
  on public.tennis_matches (scheduled_start_at);
create index tennis_matches_season_idx on public.tennis_matches (season);
create index tennis_matches_player_a_id_idx on public.tennis_matches (player_a_id);
create index tennis_matches_player_b_id_idx on public.tennis_matches (player_b_id);
create index tennis_matches_status_idx on public.tennis_matches (status);
create index tennis_player_aliases_player_id_idx
  on public.tennis_player_aliases (player_id);
create index tennis_rankings_as_of_date_idx on public.tennis_rankings (as_of_date);
create index tennis_rankings_player_id_idx on public.tennis_rankings (player_id);

alter table public.tennis_players enable row level security;
alter table public.tennis_player_aliases enable row level security;
alter table public.tennis_matches enable row level security;
alter table public.tennis_rankings enable row level security;

-- No policies for anon/authenticated: deny by default under RLS.
revoke all on table public.tennis_players from anon, authenticated;
revoke all on table public.tennis_player_aliases from anon, authenticated;
revoke all on table public.tennis_matches from anon, authenticated;
revoke all on table public.tennis_rankings from anon, authenticated;

-- Explicit service_role grants (Supabase secure defaults no longer auto-grant).
grant select, insert, update, delete on table
  public.tennis_players,
  public.tennis_player_aliases,
  public.tennis_matches,
  public.tennis_rankings
to service_role;
