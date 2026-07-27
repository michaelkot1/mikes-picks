# LiveTennisAPI notes (primary provider)

**Date:** 2026-07-26  
**Status:** Code wired; **live smoke pending** owner `LIVETENNIS_API_KEY`

## Contract (from docs / OpenAPI)

| Item | Value |
| --- | --- |
| Base URL | `https://api.livetennisapi.com/api/public/v1` |
| Auth | `Authorization: Bearer <key>` (or `X-API-Key`) |
| Health (no key) | `GET /health` |
| Live matches | `GET /matches?status=live` (Free) |
| History (Basic+) | `GET /history/matches?from=&to=` |
| Players | `GET /players`, `GET /players/{id}` |
| Tour filter vocab | `atp` \| `wta` \| `challenger` \| `itf` \| `juniors` (on `/matches`, `/fixtures`) |
| History date filter | `from` / `to` on `/history/matches` (no tour query param — filter client-side) |

## Env

```bash
# In .env (never commit):
LIVETENNIS_API_KEY=your-key-here
```

Settings field: `livetennis_api_key` (`SecretStr`).

## Smoke

```bash
uv run python -m tennis.ingestion.smoke_livetennis
```

- Missing key → exit 0 with skip notes (no network call that needs auth).
- Invalid key → exit 1 with clear unauthorized message; notes left unchanged.

## Coverage questions (fill after live smoke)

- ATP / WTA / Challenger singles depth on completed history: _(pending key)_
- Historical window: docs claim **2026 season onward** (late April 2026+) — confirm with Basic key
- Rate limits: Basic **60 req/min · 10k/day** (docs)
- Retirement / walkover: via `event_status` text (normalizer heuristics ready)
- Rankings: no standings endpoint — confirm whether `GET /players` returns ranked lists usable for `tennis_rankings`

## Gate / blocker for T1-4 live backfill

**Blocker:** owner must add a valid Basic-plan `LIVETENNIS_API_KEY` to `.env`, then re-run smoke and `--allow-live` backfill for 2026.

```bash
uv run python -m tennis.ingestion.smoke_livetennis
uv run python -m tennis.ingestion backfill --seasons 2026 --allow-live --include-rankings
```

## Default ops path (2026-07-27)

Use **Kalshi-first slate ingest** instead of full-season backfill:

```bash
uv run python -m tennis.ingestion slate --allow-live
```

See `docs/tennis/m1_slate_ingest_ops.md`. Partial history: `backfill --from/--to`.

## Archived prior provider

API-Tennis was abandoned after credential failure — see `docs/tennis/t0_api_tennis_smoke_notes.md` (historical only; not primary).
