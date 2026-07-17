-- M1-2: canonical MLS teams, provider aliases, and match fixtures.
-- Ingestion uses the Supabase secret/service key only; RLS blocks anon/auth writes.

create extension if not exists pgcrypto;

create table public.teams (
  id uuid primary key default gen_random_uuid(),
  canonical_name text not null,
  conference text,
  created_at timestamptz not null default timezone('utc', now()),
  updated_at timestamptz not null default timezone('utc', now()),
  constraint teams_canonical_name_nonempty check (char_length(btrim(canonical_name)) > 0)
);

create table public.team_aliases (
  id uuid primary key default gen_random_uuid(),
  team_id uuid not null references public.teams (id) on delete restrict,
  source_provider text not null,
  external_team_id text not null,
  name text not null,
  created_at timestamptz not null default timezone('utc', now()),
  constraint team_aliases_provider_nonempty check (char_length(btrim(source_provider)) > 0),
  constraint team_aliases_external_team_id_nonempty check (char_length(btrim(external_team_id)) > 0),
  constraint team_aliases_name_nonempty check (char_length(btrim(name)) > 0),
  constraint team_aliases_provider_name_unique unique (source_provider, name),
  constraint team_aliases_provider_external_unique unique (source_provider, external_team_id)
);

create table public.matches (
  id uuid primary key default gen_random_uuid(),
  source_provider text not null,
  external_id text not null,
  season integer not null,
  kickoff_at timestamptz not null,
  home_team_id uuid not null references public.teams (id) on delete restrict,
  away_team_id uuid not null references public.teams (id) on delete restrict,
  venue text,
  status text not null,
  home_score integer,
  away_score integer,
  created_at timestamptz not null default timezone('utc', now()),
  updated_at timestamptz not null default timezone('utc', now()),
  constraint matches_provider_nonempty check (char_length(btrim(source_provider)) > 0),
  constraint matches_external_id_nonempty check (char_length(btrim(external_id)) > 0),
  constraint matches_status_nonempty check (char_length(btrim(status)) > 0),
  constraint matches_season_positive check (season >= 1996),
  constraint matches_distinct_teams check (home_team_id <> away_team_id),
  constraint matches_scores_both_or_neither check (
    (home_score is null and away_score is null)
    or (
      home_score is not null
      and away_score is not null
      and home_score >= 0
      and away_score >= 0
    )
  ),
  constraint matches_provider_external_unique unique (source_provider, external_id)
);

create index matches_kickoff_at_idx on public.matches (kickoff_at);
create index matches_season_idx on public.matches (season);
create index matches_home_team_id_idx on public.matches (home_team_id);
create index matches_away_team_id_idx on public.matches (away_team_id);
create index matches_status_idx on public.matches (status);
create index team_aliases_team_id_idx on public.team_aliases (team_id);

alter table public.teams enable row level security;
alter table public.team_aliases enable row level security;
alter table public.matches enable row level security;

-- No policies for anon/authenticated roles: deny by default under RLS.
-- Service/secret-key clients bypass RLS for server-side ingestion only.

revoke all on table public.teams from anon, authenticated;
revoke all on table public.team_aliases from anon, authenticated;
revoke all on table public.matches from anon, authenticated;
