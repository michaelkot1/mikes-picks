# Player alias / name-match design (T0-6)

Design note for name reconciliation. Core alias **DDL shipped in T1-2**
(`supabase/migrations/20260726220000_create_tennis_core_tables.sql`);
automated Kalshi mapper + fixture tests remain T-M4.

## Goal

Map three name surfaces onto a single `tennis_players` identity so Kalshi
markets can attach to historical fixtures without guessing:

| Source | Field / shape | Example |
| --- | --- | --- |
| API-Tennis | Player display name + provider `player_key` | `"Marcos Giron"`, key `12345` |
| Kalshi | `yes_sub_title` (preferred), related subtitle fields | `"Giron"` |
| Kalshi ticker crumbs | Event stem abbreviations | `…GIRHEW` in `KXATPMATCH-26JUL27GIRHEW` |
| Optional research | Sackmann player id / name (offline only) | license-constrained |

**Rule:** prefer `yes_sub_title` for player names. Do **not** invent full names
from ticker crumbs alone.

## Shipped schema (T1-2)

`tennis_player_aliases` columns in
`20260726220000_create_tennis_core_tables.sql`:

| Column | Notes |
| --- | --- |
| `id` | UUID PK |
| `player_id` | FK → `tennis_players` |
| `source_provider` | e.g. API-Tennis / Kalshi |
| `external_player_id` | Provider-stable id |
| `name` | Raw / display alias string |
| `created_at` | UTC timestamp |

Unique on `(source_provider, external_player_id)` and
`(source_provider, name)`.

**Deferred to T-M4** (not in current DDL): optional `confidence` /
`notes` columns if curation metadata is still needed at map time.

## Proposed reconciliation flow

1. **Canonical row** in `tennis_players` (tour ATP/WTA, provider external ids).
2. **Alias rows** in `tennis_player_aliases` keyed by
   `(source_provider, external_player_id, name)` → `player_id`.
3. At market-map time (T-M4):
   - Normalize Kalshi `yes_sub_title` (trim, casefold, strip accents, drop seed tags).
   - Look up exact / normalized alias hits for both sides of the event.
   - Cross-check event date token + tournament slate against `tennis_matches`.
   - Abbreviation stems (`GIR`, `HEW`) are **hints only** after a subtitle match —
     never the sole identity signal.

## Ambiguity policy — flag, don’t guess

Leave the market **unmapped** (explicit status) when:

- Multiple `tennis_players` share the same surname / subtitle
- Only one side of the match maps cleanly
- Subtitle is missing / empty and only ticker crumbs remain
- Homonyms (e.g. common surnames) without a disambiguating first initial or
  tour/ranking context that is knowable pre-match

Downstream signals must treat unmapped markets as non-actionable. Guessing a
player to force a trade is out of policy.

## Observed from T0-5 live discovery (2026-07-26)

Live `docs/tennis/m4_market_discovery.json` samples show:

- Event tickers like `KXATPMATCH-26JUL26BROMOU` (date token + abbrev stem).
- Per-player market tickers with a short suffix (`…-MOU`, `…-BRO`).
- `yes_sub_title` / `no_sub_title` are **full names** on sampled ATP/WTA
  markets (e.g. `"Corentin Moutet"`), not surname-only — good for aliasing,
  but surname collisions can still occur; keep flag-don’t-guess.

## Open questions

1. Does API-Tennis expose a stable numeric `player_key` on fixtures and H2H
   that we can store as the primary external id?
2. Are there Kalshi tennis markets where `yes_sub_title` is surname-only or
   empty? (Live T0-5 samples were full names; keep watching on refresh.)
3. Should first-initial aliases (`M. Giron`) be auto-generated or only
   human-curated?
4. Doubles / retirement placeholders on Kalshi — exclude from v1 mapping?
5. Kalshi-driven scope (T1-6): alias table should cover players who appear
   on Kalshi tennis markets (ATP/WTA series today, including Challenger
   singles when ingested). ITF only if Kalshi lists those events.

## Out of scope / deferred

- Automated mapper + fixture tests — T-M4
- Optional `confidence` / `notes` on aliases — T-M4 if still needed
- Live orders based on partial name matches — never
