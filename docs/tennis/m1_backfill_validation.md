# T1-4 — Historical backfill validation

**Date:** 2026-07-26 (updated for LiveTennisAPI)  
**Status:** Machinery + fixture idempotency verified; **live backfill blocked** until `LIVETENNIS_API_KEY` smoke passes

## Scope (Kalshi-driven — T1-6)

Ingest match types needed to predict **any tennis market Kalshi lists today** under `KXATPMATCH` / `KXWTAMATCH` (main draw + qualification). Provider filters (LiveTennisAPI):

| LiveTennisAPI signal | Mapped `tour` | In scope |
| --- | --- | --- |
| `tour=atp` / player.tour `atp` | ATP | Yes (singles only) |
| `tour=wta` / player.tour `wta` | WTA | Yes (singles only) |
| `tour=challenger` / `challenger_men` (+ women → WTA) | ATP / WTA | Yes |
| ITF / juniors / doubles (`is_doubles`) | — | No until Kalshi discovery shows them |

Proposed seasons once credentials work: **2026** (`DEFAULT_BACKFILL_SEASONS`) — LiveTennisAPI docs state history from the 2026 season (late April 2026+).  
Upsert key: `(source_provider, external_id)` on `tennis_matches` (`source_provider=livetennis`).

## Commands

```bash
# Dry-run (no Supabase writes). CI uses injected fixtures.
uv run python -m tennis.ingestion backfill --seasons 2026 --dry-run

# Live write stays gated unless explicitly overridden:
uv run python -m tennis.ingestion backfill --seasons 2026 --allow-live --include-rankings
```

Without `--allow-live`, the pipeline exits with `live_blocked=true` (coverage/auth gate).

## Idempotency

| Check | Result |
| --- | --- |
| Fixture unit tests re-upsert same match | **Pass** — no duplicate `tennis_matches` / alias rows (`tests/tennis/`) |
| Live re-run of same window | **Not run** — awaiting `LIVETENNIS_API_KEY` |

## Spot-check vs public source

**Not run.** Do not fabricate score comparisons. Re-open after smoke:

```bash
uv run python -m tennis.ingestion.smoke_livetennis
```

## Blocker history

1. API-Tennis `tennis_api_key` returned `cod=1004` Wrong login credentials (archived: `docs/tennis/t0_api_tennis_smoke_notes.md`).
2. Owner switched primary to LiveTennisAPI Basic — code ready; live validation pending key in `.env`.
