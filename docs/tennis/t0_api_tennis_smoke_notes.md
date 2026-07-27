# API-Tennis smoke notes (T0-4 / T1-4)

**Date:** 2026-07-26  
**Status:** key present in `.env` but **live API auth failed** (value never recorded).

## Result summary (redacted)

Live probe against `https://api.api-tennis.com/tennis/`:

| Call | HTTP | Body |
| --- | --- | --- |
| `get_events` | 200 | `error=1`, `result[0].cod=1004`, `msg=Wrong login credentials` |
| `get_fixtures` (ATP/WTA, recent + 2024 week) | 200 | same credential error envelope |
| `get_standings` ATP/WTA | 200 | same credential error envelope |
| `get_livescore` | 200 | same credential error envelope |

Earlier T0-4 notes that claimed “smoke succeeded” were **incorrect**: HTTP 200 with a one-row `result` of `{cod,msg,param}` was treated as success. Smoke now treats credential / `error=1` envelopes as failure.

## Coverage notes

- **ATP / WTA tournament depth on the trial plan:** **Unknown** — cannot inspect `get_events` / plan entitlements until a valid `tennis_api_key` is configured. Public docs list Atp Singles (`265`), Wta Singles (`266`), Challenger Men Singles (`281`), plus doubles/ITF/juniors.
- **Historical fixtures / set-score availability:** **Unknown on this key.** Docs state fixtures include inline `scores` / stats when available. Not verified live.
- **Rate limits and daily quota:** **Unknown** — dashboard / plan limits not readable without a working key. No quota headers observed on the credential-error responses.
- **Retirement / walkover flags:** Normalizer uses `event_status` text heuristics (`Retired`, walkover). **Not verified live** (no fixtures returned).

## Gate / blocker for T1-4 live backfill

**Blocker:** `.env` `tennis_api_key` is rejected by API-Tennis (`cod=1004` Wrong login credentials).  
Do **not** run bulk live backfill or claim public score spot-checks until the owner replaces the key with a valid trial/paid key from [api-tennis.com](https://api-tennis.com) (not a RapidAPI host key) and re-runs smoke.

**Note:** If a terminal/httpx log ever printed the `APIkey` query param, **rotate the key** in the provider dashboard and update `.env`.

Commands after a valid key:

```bash
uv run python -m tennis.ingestion.smoke_api_tennis
uv run python -m tennis.ingestion backfill --seasons 2025 --allow-live --include-rankings
# re-run same command to confirm idempotent upserts
```
