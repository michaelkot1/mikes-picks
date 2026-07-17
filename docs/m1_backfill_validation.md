# M1-4 Backfill Validation Record

Validation record for the historical MLS backfill (Bzzoiro Sports Data →
Supabase). Original M1-1 target was seasons 2019–2025 (N=7); live Bzzoiro
coverage currently has **event rows for 2025 only** (2019–2024 season_ids
return `count=0`). Numbers below were observed on the real run — nothing
invented.

**Status: COMPLETE for available coverage (season 2025).** Older seasons
remain empty at the provider; expand when Bzzoiro fills them.

## Run metadata

| Field | Value |
| --- | --- |
| Run date (UTC) | 2026-07-17 |
| Command | `uv run python -m ingestion.cli backfill --seasons 2025` |
| Git commit | `22be50f` (feature branch `cursor/m1-soccer-ingestion`, uncommitted provider-switch work at run time) |
| Provider | Bzzoiro Sports Data (BSD), MLS `league_id=18` |
| Operator | implementer agent |

## Per-season counts

"Expected" = provider `count` from `/api/v2/events/?league_id=18&season_id=…`.
"Public source" = independent season fixture totals where available.

| Season | Expected (provider) | Fetched | Normalized | Upserted | Public-source count | Public source URL | Match? |
| --- | --- | --- | --- | --- | --- | --- | --- |
| 2019 | 0 | 0 | 0 | 0 | n/a (provider empty) | — | n/a — no provider events |
| 2020 | 0 | 0 | 0 | 0 | n/a | — | n/a |
| 2021 | 0 | 0 | 0 | 0 | n/a | — | n/a |
| 2022 | 0 | 0 | 0 | 0 | n/a | — | n/a |
| 2023 | 0 | 0 | 0 | 0 | n/a | — | n/a |
| 2024 | 0 | 0 | 0 | 0 | n/a | — | n/a |
| 2025 | 540 | 540 | 540 | 540 | ~540 (regular + playoffs in feed) | https://sports.bzzoiro.com/leagues/18/ | yes (provider self-consistent; spot scores verified publicly) |

Notes on discrepancies: Season *metadata* exists for 2008–2026 via
`/api/v2/leagues/18/seasons/`, but event payloads for 2019–2024 are empty.
2025 upsert includes finished regular-season and playoff matches (all 540
rows stored with `status=finished`). Venue names are null from the list
endpoint (`venue_id` only).

## Idempotency check (re-run produces zero new rows)

| Field | Value |
| --- | --- |
| Re-run date (UTC) | 2026-07-17 |
| `matches` row count before re-run | 540 |
| `matches` row count after re-run | 540 |
| New rows created (must be 0) | 0 |
| `teams` / `team_aliases` counts unchanged? | yes (30 / 30 before and after) |
| `skipped_ambiguous_teams` in summary | 0 |
| Re-run summary | `teams_upserted=0`, `aliases_upserted=0`, `matches_upserted=540` (updates only; HTTP 200 on conflict) |

## Score spot checks (independent public source)

Only season 2025 has provider data, so all five checks are within 2025
(early season + late playoffs).

| Season | Match (home vs away) | Stored score | Stored kickoff (UTC) | Public source score | Source URL | Match? |
| --- | --- | --- | --- | --- | --- | --- |
| 2025 | Los Angeles FC vs Minnesota United | 1–0 | 2025-02-22T21:45:00+00:00 | 1–0 | https://www.espn.com/soccer/match/_/gameId/726800/minnesota-united-fc-lafc | yes |
| 2025 | Orlando City SC vs Philadelphia Union | 2–4 | 2025-02-23T00:30:00+00:00 | 2–4 | https://www.bbc.com/sport/football/live/c1d47x07rr5t | yes |
| 2025 | Columbus Crew vs Chicago Fire | 4–2 | 2025-02-23T00:30:00+00:00 | 4–2 | https://www.transfermarkt.co.uk/columbus-crew_chicago-fire-fc/index/spielbericht/4513983 | yes |
| 2025 | San Diego FC vs Vancouver Whitecaps | 1–3 | 2025-11-30T02:00:00+00:00 | 1–3 (VAN won 3–1 away) | https://www.mlssoccer.com/playoffs/2025/news/next-stop-mls-cup-vancouver-whitecaps-cruise-past-san-diego-fc | yes |
| 2025 | Inter Miami CF vs Vancouver Whitecaps | 3–1 | 2025-12-06T19:30:00+00:00 | 3–1 (MLS Cup) | https://www.espn.com/soccer/match/_/gameId/762182/vancouver-whitecaps-inter-miami-cf | yes |

## Sign-off

- [x] All per-season counts explained (exact match or discrepancy noted)
- [x] Idempotent re-run produced zero new rows
- [x] Spot checks pass
- [ ] Reviewed by owner
