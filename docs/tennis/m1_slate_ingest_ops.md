# Tennis ingestion ops

**Default path:** Kalshi-first slate ingest — not full-season backfill.

```bash
# Today's bettable KXATPMATCH / KXWTAMATCH players → focused LiveTennis fetch → Supabase
uv run python -m tennis.ingestion slate --allow-live

# Dry-run counts (no Supabase writes)
uv run python -m tennis.ingestion slate --dry-run --allow-live
```

The slate command:

1. Discovers open Kalshi tennis markets (`KXATPMATCH`, `KXWTAMATCH`).
2. Extracts player names from `yes_sub_title` / `no_sub_title`.
3. Fetches LiveTennis **live** + **scheduled** fixtures and a **narrow history window**
   (default ~60 days from 2026-04-01, not full-year 7-day chunks).
4. Filters to fixtures involving those players and upserts to Supabase.

**Partial backfill** (when you need more history than the slate window):

```bash
uv run python -m tennis.ingestion backfill --seasons 2026 --from 2026-04-01 --to 2026-07-26 --allow-live
```

Avoid `--seasons 2026` alone without `--from/--to` — that scans the entire calendar year in
7-day paginated chunks and is slow.

See also: `docs/tennis/m1_livetennisapi_notes.md`, `TENNIS_TASKS.md`.
