# T4-5 — Secondary Kalshi tennis series (out of scope for v1)

## Primary (v1 map / snapshot / edge)

| Series | Role |
| --- | --- |
| `KXATPMATCH` | ATP (and Challenger when listed) binary match winner |
| `KXWTAMATCH` | WTA binary match winner |

Discovery, map, and snapshot ops target these series. Prefer
`yes_sub_title` for player names. Group markets by `event_ticker` (typically
two YES contracts per match event).

## Secondary / OOS for v1

Anything that is **not** a binary match-winner on the two primary series is
**out of scope** for mapping and edge until match-winner edge is proven:

- Tournament futures / outright winners
- Set winners, game totals, handicaps, ace props, and other prop markets
- Any other Kalshi tennis series tickers discovered later

The discovery classifier (`classify_tennis_contract`) marks these
`is_primary=False` with `contract_type` of `futures`, `prop`, or `unknown`.
Map/snapshot CLIs skip non-primary contracts for persistence.

## Ops vs discovery artifact

- **Discovery JSON** (`docs/tennis/m4_market_discovery.json`) may list all
  open primary-series markets for observability.
- **Map / snapshot** default to **UTC today-only** via the event-ticker date
  token (`today_only=True`). Pass `--all-open` only for deliberate backfills.
