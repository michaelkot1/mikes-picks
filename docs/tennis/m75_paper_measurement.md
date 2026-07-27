# Stage 1 paper measurement — buy-in / take-out

**Purpose:** Measure Stage 1 (pre-match) paper buy-in and take-out using the
existing tennis paper ledger. **Not** Stage 2 set-loss / mid-match trading.

**Source of record:** `tennis_paper_trades` + `tennis_paper_fills` via
`python -m tennis.signals paper --persist` and `report`.

## What is logged

| Store | Role |
| --- | --- |
| `tennis_paper_trades` | One row per accepted position: entry price/fee, exit or settlement, fee-aware `realized_pnl`, `held_to_settlement_pnl`, `exit_reason` |
| `tennis_paper_fills` | Append-only entry / exit / settlement fills (accepted or rejected) |
| `tennis_edge_observations` | Optional companion when `paper --persist` also appends edges |

Key trade fields for buy-in / take-out:

- **Buy-in (entry cost):** `(entry_price + entry_fee) × contracts`
- **Take-out (exit proceeds):** early exit → `(exit_price − exit_fee) × contracts`; settlement win → `$1 × contracts`; settlement loss → `$0`
- **Fee-aware PnL:** `realized_pnl` = take-out − buy-in (already net of Kalshi taker fee assumptions)
- **Hold benchmark:** `held_to_settlement_pnl` vs early-exit `realized_pnl` (`exit_vs_hold_pnl_delta` on the report)
- **Exit reasons:** `edge_evaporated` | `profit_lock` | `settlement` | `hold` (Stage 1 ExitPolicy is **pre-kickoff only**)

## Recommended daily ops cadence

Reuse the M7 checklist order; add an explicit paper persist + report step:

```bash
# 1–3. Today slate → map → snapshot → board (see m7_ops_checklist.md)
uv run python -m tennis.ingestion slate --allow-live
uv run python -m tennis.markets map-active
uv run python -m tennis.markets snapshot-today
uv run python -m tennis.signals board --today YYYY-MM-DD --persist

# 4. Paper simulation over today's mapped window → durable ledger
uv run python -m tennis.signals paper --today YYYY-MM-DD --persist --report

# 5. Summarize ledger (fee-aware PnL, Brier/log loss on traded edges, hold delta)
uv run python -m tennis.signals report

# 6. Optional: dry-run execute (stdout audit only — does NOT write paper rows)
uv run python -m tennis.signals execute --today YYYY-MM-DD
```

Historical / research replay (not live ops): `paper --all-open` or a frozen
`--today` window. Keep research backfill separate from the today-only live path.

## Report metrics to watch

From `python -m tennis.signals report` / `paper --report`:

| Metric | Meaning |
| --- | --- |
| `net_pnl` / `roi` | Fee-aware paper P&L and return on entry notional |
| `hit_rate` | Share of accepted trades with positive realized PnL |
| `hold_to_settlement_net_pnl` | Counterfactual if every trade held to settlement |
| `exit_vs_hold_pnl_delta` | Early-exit policy value vs hold |
| `traded_edge_brier` / `traded_edge_log_loss` | Calibration of model probs on traded contracts vs mid/settlement |
| `max_drawdown` | Path drawdown of accepted trade PnLs |

## Execute dry-run gap (intentional)

`python -m tennis.signals execute` (dry-run) prints an audit payload to stdout
and **does not** append `tennis_paper_trades` / `tennis_paper_fills`.

- **SoR for Stage 1 measurement:** `paper --persist` → `report`.
- **Execute** remains order-shape / risk-gate audit only until an owner asks
  for a thin dual-write (out of scope for T-M7.5).
- Do not treat dry-run stdout as a durable buy-in/take-out log.

## Today-only contract (ops vs research)

| Path | Window |
| --- | --- |
| Slate / execute | Exact UTC today |
| Map / board / edges / paper (default) | today ∪ today+1 via `load_matches(today_only=True)`; execute then tightens to exact today |
| Stage 2 / set-loss research | Historical finished matches + offline helpers — **not** wired to board/execute |

Do not loosen today-only filters for live ops. Use `--all-open` only for
deliberate historical scoring.
