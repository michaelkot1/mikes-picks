# T-M5 go/no-go recommendation for tennis live execution

**Status:** NO-GO (provisional) — paper machinery exists; evidence window is fixture-thin.  
**Date:** 2026-07-27  
**Branch context:** `cursor/t5-tennis-edge-paper-signals`

## Prediction framing (locked)

| Dimension | Choice |
| --- | --- |
| Target | Pre-match binary winner → Kalshi `player_a` / `player_b` YES |
| Data regime | Tennis-prefixed tables + walk-forward ladder (T-M3); Kalshi map/snapshot (T-M4) |
| Decision use case | Calibrated pre-match entry/exit signals for **paper** betting only |
| First paper model | **`tennis-elo-career-v1`** (career Elo preferred over rank; logistic optional next) |

## What T-M5 implemented

1. **Edge (T5-1)** — `model_p − break_even_yes(executable_ask)` via `tennis.markets.implied` / shared fee helpers; persist to `tennis_edge_observations`.
2. **Paper ledger (T5-2)** — `tennis_paper_trades` / `tennis_paper_fills`; chronological simulator; fixture replay freeze date **2026-07-19 UTC**.
3. **Report + this artifact (T5-3)** — `python -m tennis.signals report|paper --report`; empty ledger returns a valid zeroed report.
4. **No live orders (T5-4)** — no `execute` subcommand; CLI always reports `live_orders: false`.

## Ops discipline

- Live/ops **edges** path is **today-only by default** (UTC today filters; reuse M4 slate/map/snapshot discipline). Use `--all-open` only deliberately.
- Paper historical replay may use a fixture window (documented freeze: `2026-07-19`).

## Runnable evidence (fixture / unit)

```bash
uv run pytest tests/tennis/test_signal_edge.py tests/tennis/test_paper_replay.py tests/tennis/test_signals_cli.py -q
uv run python -m tennis.signals report
uv run python -m tennis.signals edges --model-version tennis-elo-career-v1
# today_only=true, live_orders=false — no execute command exists
```

| Metric | Value (fixture replay) |
| --- | --- |
| Model version | `tennis-elo-career-v1` |
| Replay freeze | 2026-07-19 UTC |
| Sample | Synthetic single-match fixture (not a live season window) |
| Net P&L (fixture win path) | Hand-checked fee math only — **not** a profitability claim |

### Fees / fills assumptions (MLS settings defaults — not tennis SPEC)

```
signal_min_entry_edge=0.03
signal_uncertainty_margin=0.02
signal_exit_edge_floor=0.0
signal_profit_lock_dollars=0.05
paper_contracts_per_trade=1
paper_min_ask_depth=1
```

**Fee note:** assumes Kalshi general-market 7% taker via `markets.implied`. **`TENNISMATCH.pdf` is not in this repo** — tennis-specific fee schedule unconfirmed; owner should verify before any live path.

## Provisional recommendation

**Do not proceed to T-M7 live execution.**

T-M5 delivers edge + paper machinery on tennis-prefixed tables. It does **not** yet show positive expected edge after fees on a meaningful live mapped window. Live season Elo bake-off vs Kalshi mid still needs populated matches + snapshots.

**Revisit live go when:**

1. Owner sets tennis entry/exit thresholds (or explicitly accepts MLS defaults).
2. Owner decides shared vs tennis-only bankroll / risk limits.
3. Fee schedule confirmed against Kalshi tennis PDF / published schedule.
4. `python -m tennis.signals paper --model-version tennis-elo-career-v1 --report` over a real mapped window is attached here with sample size large enough for an honest read.

## Owner notes (open)

- [ ] Confirm or replace MLS signal threshold defaults for tennis
- [ ] Shared vs tennis-only bankroll / risk (blocks T-M7)
- [ ] Verify tennis fee schedule (`TENNISMATCH.pdf` / Kalshi docs)
- [ ] Apply migration `20260727060000_create_tennis_predictions_edges_paper.sql` on remote Supabase
