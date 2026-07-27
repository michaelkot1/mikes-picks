# T1-1 — Tennis history provider decision

**Date:** 2026-07-26 (updated: LiveTennisAPI primary)  
**Status:** Primary switched to LiveTennisAPI after API-Tennis auth failure

## Decision

| Role | Provider | Criteria |
| --- | --- | --- |
| **Primary** | [LiveTennisAPI](https://livetennisapi.com) | REST base `https://api.livetennisapi.com/api/public/v1`; Bearer / `X-API-Key` auth. History via `GET /history/matches` (Basic+). Env: `LIVETENNIS_API_KEY`. |
| **Fallback** | Matchstat Tennis API (RapidAPI) | Switch only if LiveTennisAPI **coverage** or **rate limits** block a T-M1/T-M2 milestone. Env: `matchstat_rapidapi_key` / `matchstat_rapidapi_host` (optional). |
| **Deprecated** | API-Tennis | Abandoned as primary after `cod=1004` Wrong login credentials on the configured key (see archived `docs/tennis/t0_api_tennis_smoke_notes.md`). |
| **Research only** | Jeff Sackmann CSVs | Offline method checks; **not** production trading features (CC BY-NC-SA). |
| **Last resort** | SofaScore / Flashscore scrape | Owner approval required; not a default path. |

This matches `TENNIS_PLAN.md` §3a. Notes: `docs/tennis/m1_livetennisapi_notes.md`.

## Why the switch (2026-07-26)

From the API-Tennis T0-4 probe (`docs/tennis/t0_api_tennis_smoke_notes.md`):

- Configured `tennis_api_key` returned **`cod=1004` Wrong login credentials** on all probed methods.
- Owner decision: stop relying on api-tennis.com; use LiveTennisAPI Basic plan (historical games unlocked).

## LiveTennisAPI plan notes (docs)

| Tier | Relevant unlocks | Rate limits |
| --- | --- | --- |
| Free | live/upcoming matches, players, fixtures | 30/min · 1k/day |
| **Basic** (owner plan) | `/history/matches`, per-match point tape | 60/min · 10k/day |
| Pro | events, market prices, bulk monthly packages | 300/min · 100k/day |

**History depth (documented):** 2026 season onward (point-by-point from late April 2026). Pre-2026 seasons are **not** available via Basic history listing.

**Rankings gap:** no dedicated standings endpoint; player objects expose `ranking` / `ranking_points` (best-effort via `GET /players`).

## Fallback trigger

Move work to Matchstat RapidAPI only when:

1. A valid LiveTennisAPI Basic key still cannot return Kalshi-relevant singles history needed for Elo backtest, **or**
2. Documented rate limits make season-range backfill impractical within project timeline.

Do not dual-write both providers into `tennis_matches` without an explicit dual-source design (out of scope for T-M1).
