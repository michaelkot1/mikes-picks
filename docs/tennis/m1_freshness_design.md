# T1-5 — Tennis data freshness job design

**Date:** 2026-07-26  
**Status:** Design only — **implementation deferred** until live backfill unblocks

## Goals

Keep `tennis_matches` and `tennis_rankings` current enough for pre-match feature
builds and Kalshi slate mapping, without burning API quota.

## Cadence (proposed)

| Job | Cadence | Window | Notes |
| --- | --- | --- | --- |
| Upcoming slate | Every 6h | `today − 1d` → `today + 7d` | ATP+WTA singles `get_fixtures` |
| Results settle | Every 2h during tour days | `today − 2d` → `today` | Re-fetch to fill set scores / winner / retirement flags |
| Rankings | Weekly (Monday UTC) + on-demand | Current standings | `get_standings` ATP and WTA; store `as_of_date` = fetch UTC date |
| Deep repair | Manual / weekly | Owner-specified range | Same backfill CLI with chunked dates |

## Re-fetch rules

- Always upsert on `(source_provider, external_id)` — safe to re-pull.
- Prefer small date chunks (7 days) to stay under rate limits.
- Do not delete rows on miss; log gaps for manual repair.
- Rankings are append/upsert by `(source_provider, as_of_date, tour, player_id)` — never overwrite a prior Monday with a different as-of without a new date key.

## Observability

- Structured logs: provider, date window, fixtures_fetched, matches_upserted,
  skipped_ambiguous_players, duration, dry_run.
- Exit codes: `0` success, `2` live-blocked / explicit gate, `1` hard failure.
- Future (T-M2+): optional `tennis_ingest_runs` table mirroring soccer backtest-run
  hygiene — **not** created in T-M1.

## Deferral

Scheduler (cron / GitHub Action / local launchd) is **not** wired in T-M1. Implement
after T1-4 live backfill validation passes and quota is known.
