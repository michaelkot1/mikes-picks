-- M4-3: live point-in-time market snapshots alongside archived candlesticks.
-- Decision: live observations use interval_minutes = 0 with a zero-width
-- period (period_start_at = period_end_at = observed_at). This keeps the
-- existing append-only uniqueness key
-- (source_provider, market_ticker, period_end_at, interval_minutes) valid
-- for both candles and live quotes without a second table.

alter table public.market_snapshots
  add column yes_bid numeric(12, 6),
  add column yes_ask numeric(12, 6),
  add column no_bid numeric(12, 6),
  add column no_ask numeric(12, 6),
  add column order_book_summary jsonb;

alter table public.market_snapshots
  drop constraint market_snapshots_interval_valid;
alter table public.market_snapshots
  add constraint market_snapshots_interval_valid check (
    interval_minutes in (0, 1, 60, 1440)
  );

alter table public.market_snapshots
  drop constraint market_snapshots_period_valid;
alter table public.market_snapshots
  add constraint market_snapshots_period_valid check (
    observed_at = period_end_at
    and (
      (interval_minutes = 0 and period_start_at = period_end_at)
      or (interval_minutes > 0 and period_start_at < period_end_at)
    )
  );
