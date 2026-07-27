# T-M7 tennis gated live execution — ops checklist

**Status:** dry-run path available; **live remains OFF** (`tennis_live_orders=false`).  
**Paper gate:** see [`m5_go_no_go_recommendation.md`](m5_go_no_go_recommendation.md) — current recommendation is **NO-GO**.  
**Do not** set `tennis_live_orders=true` without written owner sign-off **and** a cleared paper go/no-go.

## Enable / disable

| Flag | Default | Meaning |
| --- | --- | --- |
| `tennis_live_orders` | `false` | Tennis-only live gate. Independent of MLS `live_orders`. |
| `live_orders` | `false` | MLS only — tennis execute **never** reads this flag. |
| `risk_kill_switch` | `false` | When `true`, refuse tennis live path even if `tennis_live_orders=true`. |
| `risk_max_contracts` | `1` | Max contracts per order (enforced on live path). |
| `risk_max_notional_dollars` | `10.0` | Max price×count per order (enforced on live path). |

**Enable (blocked until owner sign-off):**

1. Confirm paper go/no-go is GO (update or supersede M5 artifact).
2. Record written owner approval (who / date / bankroll decision) in `TENNIS_PLAN.md` §7 Decisions.
3. Set `tennis_live_orders=true` in `.env` only for the intended session.
4. Keep `risk_kill_switch=false` unless you need an emergency halt.

**Disable / emergency:**

1. Set `tennis_live_orders=false` (or remove the override).
2. Or set `risk_kill_switch=true` to refuse live POSTs immediately.
3. Rotate Kalshi API key + RSA private key if a secret may have leaked (see below).

## Key rotation

1. Generate / rotate Kalshi API key and RSA private key in the Kalshi dashboard.
2. Update `.env` (`kalshi_api_key`, `kalshi_private_key`) — never commit.
3. Restart any long-running process that cached settings.
4. Confirm dry-run still works: `uv run python -m tennis.signals execute --today YYYY-MM-DD`.

## Today-only rule (execute)

**Execute candidates use exact UTC calendar today** (`scheduled_start_at` date in UTC == `--today` or wall-clock UTC today).

| Path | Window |
| --- | --- |
| Slate ingest (`tennis.ingestion slate`) | Exact UTC today (scheduled gate) |
| Execute (`tennis.signals execute`) | **Exact UTC today** (default; `--all-open` opt-in) |
| `TennisMarketRepository.load_matches(today_only=True)` | today ∪ today+1 UTC (Kalshi US-local date token / late starts) — used by map/board/edges |

`--all-open` is **not** the default and must not be used for routine live ops.

Execute does **not** fetch full-tour LiveTennis player sets; it reads Supabase mappings / predictions / snapshots only.

## Recommended ops order (today slate → paper measure → dry-run)

One-command paper-live demo (T-M8; **no live orders**):

```bash
uv run python -m tennis.ops paper-demo --csv
# later: score ALL persisted predictions vs finished outcomes
uv run python -m tennis.signals review --day YYYY-MM-DD
```

Equivalent step-by-step:

```bash
# 1. Ingest today's Kalshi-mapped players/fixtures (not full-tour)
uv run python -m tennis.ingestion slate --allow-live

# 2. Map + snapshot today's markets
uv run python -m tennis.markets map-active --list-unmapped
uv run python -m tennis.markets snapshot-today

# 3. Board (BUY/PASS indicator) — optional --persist for predictions
uv run python -m tennis.signals board --today YYYY-MM-DD --persist

# 4. Stage 1 paper ledger (buy-in / take-out SoR) — see m75_paper_measurement.md
uv run python -m tennis.signals paper --today YYYY-MM-DD --persist --report
uv run python -m tennis.signals report

# 5. Dry-run execute (stdout audit only; does NOT write paper trades)
uv run python -m tennis.signals execute --today YYYY-MM-DD
```

**Paper measurement:** durable buy-in/take-out lives in `tennis_paper_trades` /
`tennis_paper_fills` via step 4. Details:
[`m75_paper_measurement.md`](m75_paper_measurement.md). T-M8 demo notes:
[`m8_paper_demo_notes.md`](m8_paper_demo_notes.md).

**Stage 2 set-loss:** researched separately; **NO-GO** and not coupled into
execute — [`m75_go_no_go.md`](m75_go_no_go.md).

Dry-run audit payload shape (high level):

- `mode`: `"dry_run"`
- `tennis_live_orders`: `false`
- `live_orders`: `false` (MLS flag unused)
- `today_rule`: `"exact_utc_today"`
- `orders`: list of request payloads (`ticker`, `side`, `count`, `price`, `client_order_id`, `match_id`, `contract_outcome`, `reason`, `kalshi_body`)
- `submitted`: `0`

## Live enable gate (T7-5)

Live flip requires **all** of:

1. Written owner sign-off recorded in `TENNIS_PLAN.md` §7.
2. Paper gate clear (M5 artifact no longer NO-GO, or explicit superseding GO).
3. Ops checklist reviewed; kill switch known; bankroll decision confirmed.
4. `tennis_live_orders=true` only for the approved window — restore `false` after.

Until then, leave `tennis_live_orders=false` in `.env` / `.env.example`.
