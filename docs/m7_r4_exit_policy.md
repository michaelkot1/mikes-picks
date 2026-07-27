# M7-R4 — Exit policy vs hold (archive candles)

**Status:** research complete (thin archive sample) — **not** owner-signed SPEC policy  
**Date:** 2026-07-26  
**Branch:** `cursor/m7-research-r1-r4`  
**Model:** `poisson-independent-v1-archive`  
**Live orders:** none

## Question

Do protect-profit / edge-evaporated exits improve realized paper P&L vs force-hold-to-settlement on archived pre-kickoff candles?

## Candle-proxy limits (honesty)

- Archive path uses 60m candlesticks (`yes_ask_close` / `yes_bid_close`).
- No reliable ask depth → paper does not reject on depth for pure candles.
- Bid/ask closes are **not** live top-of-book; early exits can look better/worse than true liquidation would.
- Therefore exit Δ vs hold is directional research only — not proof of live profitability.

## Method

```bash
uv run python -m signals research-exit \
  --model-version poisson-independent-v1-archive
```

Shared entry policy: settings defaults (`min_edge=0.03`, `uncertainty=0.02`), unbounded first-signal timing.

## Results (2026-07-26 archive)

| Config | Net P&L | Hold net | Exit vs hold Δ | Notes |
| --- | --- | --- | --- | --- |
| force_hold | **-2.01** | -2.01 | 0.00 | baseline |
| defaults_floor0_lock0.05 | **-1.86** | -2.01 | **+0.15** | current settings |
| floor0_lock0.10 | -1.86 | -2.01 | +0.15 | same as defaults here |
| floor_neg0.02_lock0.05 | -2.01 | -2.01 | 0.00 | looser evaporate ≈ hold |
| profit_lock_only | -2.01 | -2.01 | 0.00 | no early exit fired |
| edge_evap_only | -1.86 | -2.01 | +0.15 | matches defaults |

Trades = 8; hit rate = 0.0 on all variants.

## Recommendation → SPEC.md §1 (provisional)

1. Keep **`signal_exit_edge_floor=0.0`** and **`signal_profit_lock_dollars=0.05`** as provisional defaults — they beat force-hold by +0.15 on this sample via edge-evaporated exits.
2. Do **not** raise the profit-lock to $0.10 yet (no incremental gain here).
3. Do **not** set a negative exit floor (collapsed to hold).
4. Re-run after fuller `archive-settled` coverage; if Δ stays near zero, owner may defer exits and force-hold until live books exist.

**TODO (owner):** accept provisional floors/lock, or defer exits until live depth is available.
