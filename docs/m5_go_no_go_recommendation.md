# M5 go/no-go recommendation for live execution (provisional)

**Status:** PROVISIONAL — blocked on owner decisions; archive paper window now exists but is thin and candle-based.  
**Date:** 2026-07-17 *(updated 2026-07-26: M6.5 settled archive + settlement-aware paper attached)*  
**Branch context:** `cursor/m6.5-settled-archive` (builds on M5–M6 foundations)

## Prediction framing (locked)

| Dimension | Choice |
| --- | --- |
| Target | Pre-game MLS 1X2 → binary Kalshi home/draw/away YES contracts |
| Data regime | ~540 structured MLS 2025 matches + 2026 fixtures; partial settled Kalshi candle archive |
| Decision use case | Calibrated pre-game entry/exit signals for **paper** betting only |

## What M5 implemented

1. **Edge computation (M5-1)** — model probability vs fee-adjusted break-even (`markets.implied`), persisted to `edge_observations` with quote/fee/break-even/model/uncertainty fields; mappings carry explicit `contract_outcome`.
2. **Entry signals (M5-2)** — parameterized `EntryPolicy` (settings-driven thresholds); conservative edge = model lower bound − break-even; uncertainty from earlier folds / configured margin only.
3. **Exit signals (M5-3)** — parameterized `ExitPolicy`; liquidation at YES bid − exit fee; pre-kickoff only (`edge_evaporated`, `profit_lock`); chronological paper path compares exits vs hold-to-settlement.
4. **Paper ledger (M5-4)** — append-only `paper_trades` / `paper_fills`; simulator rejects missing quotes / insufficient depth; report covers net P&L, ROI, hit rate, drawdown, traded-edge calibration, hold benchmark. **No live order endpoints.**
5. **This recommendation (M5-5)** — evidence template; not a profitability claim.

## M6.5 archive paper evidence (2026-07-26)

Commands (no live orders):

```bash
uv run python -m markets map-settled
# mapped_1x2=129, unmapped=24 (listed), ambiguous=0; KXMLSGAME settled 1X2 only

uv run python -m markets archive-settled --interval 60
# intended bulk path; full 129-ticker live backfill blocked by Kalshi ConnectError
# at verification time. Partial DB coverage used below: 37/129 mapped tickers
# with interval=60 candles (~6290 market_snapshots rows total).

uv run python -m signals predict --targets archive --model poisson \
  --no-calibrate --persist --model-version poisson-independent-v1-archive
# archive_scored=42, fold_scheme=across-seasons, live_orders=false

uv run python -m signals paper --model-version poisson-independent-v1-archive --report
```

| Metric | Value |
| --- | --- |
| Model version | `poisson-independent-v1-archive` |
| Entry signals fired | 8 |
| Accepted trades (settled/exited) | 8 |
| Fills accepted / rejected | 16 / 0 |
| Net P&L | **-1.86** |
| ROI | -0.925 |
| Hit rate | 0.0 |
| Max drawdown (paper path) | -1.86 |
| Hold-to-settlement net P&L | -2.01 |
| `exit_vs_hold_pnl_delta` | **+0.15** (exits beat hold on this tiny sample) |
| Traded-edge Brier | ≈0.124 |
| Traded-edge log loss | ≈8.08 |
| Traded-edge ECE | ≈0.666 |

### Fees / fills assumptions (settings defaults — not SPEC policy)

```
signal_min_entry_edge=0.03
signal_uncertainty_margin=0.02
signal_exit_edge_floor=0.0
signal_profit_lock_dollars=0.05
paper_contracts_per_trade=1
paper_min_ask_depth=1
```

Candle path uses `yes_ask_close` / `yes_bid_close` when live book fields are absent; depth is treated as unknown (not rejected) for pure candlesticks. **Candle archive is a weaker fill proxy than a live book** (spread/depth/slippage less faithful) — necessary for pre-live research, not sufficient proof of live profitability.

### Honest read

- Sample is too small (8 trades, partial May-2026 candle coverage) to support a go decision.
- Net P&L negative; hit rate 0 on this window. Exit policy slightly beat hold (`+0.15`) but that is not a profitability claim.
- Full settled archive backfill still needs a successful `archive-settled` pass when Kalshi connectivity recovers.
- **Owner open Q (unchanged):** does archive paper alone satisfy M6 exit for M7 gating? Still **open** — do not improvise yes.

## Runnable evidence available today

- Unit/integration tests under `tests/signals/` and `tests/markets/test_archive_settled.py`.
- CLI: `python -m markets map-settled|archive-settled`; `python -m signals predict --targets archive`; `python -m signals edges|paper` (`live_orders: false`).
- Backtest ladder optionally scores a fee-adjusted market-implied baseline when mapped 1X2 snapshots exist.

## Evidence gaps that still block **M7** (live execution)

| Gap | Why it blocks **M7** |
| --- | --- |
| Thin / incomplete archive window | Only 37/129 mapped tickers have interval-60 candles; full backfill pending Kalshi API recovery. |
| Owner go/no-go thresholds | `SPEC.md` does not exist; no agreed min ROI, max drawdown, min trades, or calibration floor. |
| Trade size / fill assumptions | Defaults are conservative placeholders in settings. |
| Candle vs live-book ceiling | Archived OHLC closes understate live fill risk; need live mapped board or owner-accepted archive gate. |
| Owner M6-exit-via-archive decision | Explicit yes/no still required (PLAN §7 / TASKS M6.5 flag). |

## Provisional recommendation

**Do not proceed to M7 live execution** on this archive paper alone.

M6.5 delivers the *machinery* and a first settlement-aware paper attachment. It does **not** yet show positive expected edge surviving fees on a meaningful window. Claiming profitability would violate the project's honesty bar.

**Revisit M7 go when all of the following are true:**

1. Owner writes go/no-go thresholds into `SPEC.md` (min net edge after fees, max drawdown, min sample size, calibration requirements).
2. Settled archive coverage is re-run to completion (`archive-settled`) **or** live `KXMLSGAME` is mapped with a board window (**M6**).
3. `python -m signals paper --model-version <calibrated> --report` over that fuller window is attached here (replace/extend the 2026-07-26 table).
4. Owner answers whether archive paper alone can satisfy M6 exit, and signs off on the filled report.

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
- [ ] **Does settled candle archive paper alone satisfy M6 exit for M7 gating?** (still open)
