-- T4-2: tennis-prefixed market↔match mappings and append-only snapshots.
-- FK targets tennis_matches only — never soccer matches / market_* tables.
-- Live snapshots use interval_minutes = 0 with zero-width periods (same
-- convention as MLS market_snapshots).

create table public.tennis_market_match_mappings (
  market_ticker text primary key,
  series_ticker text,
  match_id uuid references public.tennis_matches (id) on delete set null,
  mapping_status text not null,
  contract_type text,
  -- YES-side relative to tennis_matches.player_a_id / player_b_id.
  contract_outcome text,
  candidate_match_ids uuid[] not null default '{}',
  mapping_note text,
  created_at timestamptz not null default timezone('utc', now()),
  updated_at timestamptz not null default timezone('utc', now()),
  constraint tennis_market_mapping_ticker_nonempty check (
    char_length(btrim(market_ticker)) > 0
  ),
  constraint tennis_market_mapping_status_valid check (
    mapping_status in ('mapped', 'unmapped', 'ambiguous')
  ),
  constraint tennis_market_mapping_match_consistent check (
    (mapping_status = 'mapped' and match_id is not null)
    or (mapping_status <> 'mapped' and match_id is null)
  ),
  constraint tennis_market_mapping_outcome_valid check (
    contract_outcome is null
    or contract_outcome in ('player_a', 'player_b')
  ),
  constraint tennis_market_mapping_outcome_requires_mapped check (
    contract_outcome is null or mapping_status = 'mapped'
  )
);

create table public.tennis_market_snapshots (
  id uuid primary key default gen_random_uuid(),
  source_provider text not null default 'kalshi',
  market_ticker text not null,
  match_id uuid references public.tennis_matches (id) on delete set null,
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
  yes_bid numeric(12, 6),
  yes_ask numeric(12, 6),
  no_bid numeric(12, 6),
  no_ask numeric(12, 6),
  order_book_summary jsonb,
  created_at timestamptz not null default timezone('utc', now()),
  constraint tennis_market_snapshots_provider_nonempty check (
    char_length(btrim(source_provider)) > 0
  ),
  constraint tennis_market_snapshots_ticker_nonempty check (
    char_length(btrim(market_ticker)) > 0
  ),
  constraint tennis_market_snapshots_interval_valid check (
    interval_minutes in (0, 1, 60, 1440)
  ),
  constraint tennis_market_snapshots_period_valid check (
    observed_at = period_end_at
    and (
      (interval_minutes = 0 and period_start_at = period_end_at)
      or (interval_minutes > 0 and period_start_at < period_end_at)
    )
  ),
  constraint tennis_market_snapshots_source_period_unique unique (
    source_provider, market_ticker, period_end_at, interval_minutes
  )
);

create index tennis_market_match_mappings_match_id_idx
  on public.tennis_market_match_mappings (match_id);
create index tennis_market_match_mappings_outcome_idx
  on public.tennis_market_match_mappings (match_id, contract_outcome)
  where mapping_status = 'mapped' and contract_outcome is not null;
create index tennis_market_snapshots_match_observed_idx
  on public.tennis_market_snapshots (match_id, observed_at);
create index tennis_market_snapshots_ticker_observed_idx
  on public.tennis_market_snapshots (market_ticker, observed_at);

alter table public.tennis_market_match_mappings enable row level security;
alter table public.tennis_market_snapshots enable row level security;

revoke all on table public.tennis_market_match_mappings from anon, authenticated;
revoke all on table public.tennis_market_snapshots from anon, authenticated;

grant select, insert, update, delete on table
  public.tennis_market_match_mappings
to service_role;
grant select, insert on table public.tennis_market_snapshots to service_role;
