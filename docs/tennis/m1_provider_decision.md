# T1-1 — Tennis history provider decision

**Date:** 2026-07-26  
**Status:** Confirmed primary/fallback; **live trial auth currently failing**

## Decision

| Role | Provider | Criteria |
| --- | --- | --- |
| **Primary** | [API-Tennis](https://api-tennis.com) | Fixtures (`get_fixtures`), set scores inline, standings (`get_standings`), H2H. Env: `tennis_api_key`. |
| **Fallback** | Matchstat Tennis API (RapidAPI) | Switch only if API-Tennis **coverage** or **rate limits** block a T-M1/T-M2 milestone. Env: `matchstat_rapidapi_key` / `matchstat_rapidapi_host` (optional). |
| **Research only** | Jeff Sackmann CSVs | Offline method checks; **not** production trading features (CC BY-NC-SA). |
| **Last resort** | SofaScore / Flashscore scrape | Owner approval required; not a default path. |

This matches `TENNIS_PLAN.md` §3a. §3a cost/coverage figures are **not** revised with plan-depth numbers because the current key cannot authenticate.

## Trial findings (cite T0-4)

From `docs/tennis/t0_api_tennis_smoke_notes.md` (2026-07-26 live probe):

- `tennis_api_key` is set locally but API-Tennis returns **`cod=1004` Wrong login credentials** on all probed methods (HTTP 200 error envelope).
- ATP/WTA tournament depth on the trial plan: **unknown until valid key**
- Historical fixtures / set-score availability: **unknown until valid key** (docs claim inline scores)
- Rate limits and daily quota: **unknown until valid key**
- Retirement / walkover flags: normalizer heuristics ready; **not verified live**

**Honest gate:** bulk live backfill remains blocked until a valid key returns real fixtures. Do not fake spot-checks.

## Fallback trigger

Move work to Matchstat RapidAPI only when:

1. A valid API-Tennis key still cannot return Kalshi-relevant singles history needed for Elo backtest, **or**
2. Documented rate limits make season-range backfill impractical within project timeline.

Do not dual-write both providers into `tennis_matches` without an explicit dual-source design (out of scope for T-M1).
