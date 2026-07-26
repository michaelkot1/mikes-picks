# M5 go/no-go recommendation for live execution (provisional)

**Status:** PROVISIONAL — blocked on owner decisions and a meaningful paper window.  
**Date:** 2026-07-17 *(clarified 2026-07-25: next product step is **M6 visibility board**; live Kalshi execution is **M7**)*  
**Branch context:** `cursor/m5-edge-signals` (builds on M2–M4 foundations)

## Prediction framing (locked)

| Dimension | Choice |
| --- | --- |
| Target | Pre-game MLS 1X2 → binary Kalshi home/draw/away YES contracts |
| Data regime | ~540 structured MLS 2025 matches; sparse historical Kalshi snapshots; live 2026 markets |
| Decision use case | Calibrated pre-game entry/exit signals for **paper** betting only |

## What M5 implemented

1. **Edge computation (M5-1)** — model probability vs fee-adjusted break-even (`markets.implied`), persisted to `edge_observations` with quote/fee/break-even/model/uncertainty fields; mappings carry explicit `contract_outcome`.
2. **Entry signals (M5-2)** — parameterized `EntryPolicy` (settings-driven thresholds); conservative edge = model lower bound − break-even; uncertainty from earlier folds / configured margin only.
3. **Exit signals (M5-3)** — parameterized `ExitPolicy`; liquidation at YES bid − exit fee; pre-kickoff only (`edge_evaporated`, `profit_lock`); chronological paper path compares exits vs hold-to-settlement.
4. **Paper ledger (M5-4)** — append-only `paper_trades` / `paper_fills`; simulator rejects missing quotes / insufficient depth; report covers net P&L, ROI, hit rate, drawdown, traded-edge calibration, hold benchmark. **No live order endpoints.**
5. **This recommendation (M5-5)** — evidence template; not a profitability claim.

## Runnable evidence available today

- Unit/integration tests under `tests/signals/` verify hand-computed edge, fee math, mapping outcomes, leakage guards, entry/exit rules, fill rejection, settlement P&L, and ledger idempotency.
- CLI: `python -m signals edges|paper` (paper path declares `live_orders: false`).
- Backtest ladder optionally scores a fee-adjusted market-implied baseline when mapped 1X2 snapshots exist.

## Evidence **not** yet available (do not invent)

| Gap | Why it blocks **M7** (live execution) |
| --- | --- |
| Meaningful live/paper window | Kalshi open markets are 2026; Supabase matches were primarily 2025 → `map-active` yields unmapped until 2026 fixtures are ingested (**M6-1**). |
| Owner go/no-go thresholds | `SPEC.md` does not exist; no agreed min ROI, max drawdown, min trades, or calibration floor. |
| Trade size / fill assumptions | Defaults are conservative placeholders in settings (`paper_contracts_per_trade=1`, `paper_min_ask_depth=1`, `signal_min_entry_edge=0.03`, …). |
| Multi-season walk-forward of traded edges | Only within-season 2025 history for model folds; market history sparse. |

## Provisional recommendation

**Next step: M6 — MLS prediction visibility + buy indicator** (decision board; no live orders).

**Do not proceed to M7 live execution** until the paper window and owner gates below are met.

M5 delivers the *machinery* to measure post-fee edge and paper P&L. It does **not** yet deliver a paper report over a meaningful window that shows positive expected edge surviving fees and realistic fills. Claiming profitability without that window would violate the project's honesty bar.

**Revisit M7 go when all of the following are true:**

1. Owner writes go/no-go thresholds into `SPEC.md` (min net edge after fees, max drawdown, min sample size, calibration requirements).
2. 2026 MLS fixtures are ingested and mapped to live Kalshi markets (**M6**) **or** a sufficient historical snapshot archive exists for 2025 mapped markets.
3. `python -m signals paper --model-version <calibrated> --report` is run over that window and the report is attached here with numbers (net P&L, ROI, hit rate, exit-vs-hold delta, traded-edge Brier/log loss).
4. Owner sign-off on the filled report.

## Conservative defaults in use (override via `.env`)

```
signal_min_entry_edge=0.03
signal_uncertainty_margin=0.02
signal_exit_edge_floor=0.0
signal_profit_lock_dollars=0.05
paper_contracts_per_trade=1
paper_min_ask_depth=1
```

These are **not** product policy — they keep the system runnable for tests and dry runs.

## Owner decisions required

- [ ] Meaningful evaluation window definition (dates, min mapped markets, min paper trades)
- [ ] Trade size and fill/depth assumptions
- [ ] Objective go/no-go thresholds for M7 (live execution)
- [ ] Confirm whether provisional defaults above are acceptable until SPEC lands
