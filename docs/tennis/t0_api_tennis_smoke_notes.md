# API-Tennis smoke notes (archived — not primary)

**Date:** 2026-07-26  
**Status:** **Superseded.** Primary provider is now **LiveTennisAPI** — see `docs/tennis/m1_livetennisapi_notes.md` and `docs/tennis/m1_provider_decision.md`.

## Why archived

Live probe against `https://api.api-tennis.com/tennis/` with the configured `tennis_api_key` returned HTTP 200 error envelopes (`error=1`, `cod=1004`, `msg=Wrong login credentials`) on `get_events`, `get_fixtures`, `get_standings`, and `get_livescore`.

Owner decision (2026-07-26): stop relying on api-tennis.com; switch to LiveTennisAPI Basic.

## Historical probe summary (redacted)

| Call | HTTP | Body |
| --- | --- | --- |
| `get_events` | 200 | `error=1`, `result[0].cod=1004`, `msg=Wrong login credentials` |
| `get_fixtures` / `get_standings` / `get_livescore` | 200 | same credential error envelope |

Do **not** treat this file as the current ingestion source of truth.
