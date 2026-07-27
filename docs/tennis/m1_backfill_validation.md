# T1-4 — Historical backfill validation

**Date:** 2026-07-26  
**Status:** Machinery + fixture idempotency verified; **live backfill blocked** on invalid API-Tennis credentials

## Scope (Kalshi-driven — T1-6)

Ingest match types needed to predict **any tennis market Kalshi lists today** under `KXATPMATCH` / `KXWTAMATCH` (main draw + qualification). Provider filters:

| API-Tennis `event_type` | Mapped `tour` | In scope |
| --- | --- | --- |
| Atp Singles (`265`) | ATP | Yes |
| Wta Singles (`266`) | WTA | Yes |
| Challenger Men Singles (`281`) | ATP | Yes (not Tour-limited) |
| ITF / doubles / juniors | — | No until Kalshi discovery shows them |

Proposed seasons once credentials work: **2024–2025** (`DEFAULT_BACKFILL_SEASONS`).  
Upsert key: `(source_provider, external_id)` on `tennis_matches`.

## Commands

```bash
# Dry-run (no Supabase writes). CI uses injected fixtures.
uv run python -m tennis.ingestion backfill --seasons 2024-2025 --dry-run

# Live write stays gated unless explicitly overridden:
uv run python -m tennis.ingestion backfill --seasons 2025 --allow-live --include-rankings
```

Without `--allow-live`, the pipeline exits with `live_blocked=true` (coverage/auth gate).

## Idempotency

| Check | Result |
| --- | --- |
| Fixture unit tests re-upsert same match | **Pass** — no duplicate `tennis_matches` / alias rows (`tests/tennis/`) |
| Live re-run of same window | **Not run** — API returns `cod=1004` Wrong login credentials |

## Spot-check vs public source

| Check | Result |
| --- | --- |
| Sample finished match set scores vs ATP/WTA official or ESPN | **Blocked** — no live fixtures (invalid key). Not faked. |
| Retirement / walkover flags | **Blocked** — same |
| Ranking as-of vs official Monday list | **Blocked** — same |

## Blocker (precise)

API-Tennis live calls with the configured `tennis_api_key` return HTTP 200 + `error=1` / `cod=1004` / `msg=Wrong login credentials` for `get_events`, `get_fixtures`, `get_standings`, and `get_livescore`. See `docs/tennis/t0_api_tennis_smoke_notes.md`.

Remote Supabase tennis tables **are** applied (T1-2 verified via MCP); ingestion code can write once a valid key is available.
