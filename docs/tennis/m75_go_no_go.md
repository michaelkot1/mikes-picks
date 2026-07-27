# T-M7.5 go/no-go — set-loss / live Stage 2

**Status:** **NO-GO** (default)  
**Date:** 2026-07-27  
**Branch:** `cursor/t75-set-loss-research`

## Verdict

**Do not couple Stage 2 set-loss / mid-match entry into the T-M7 live path.**  
Leave `tennis_live_orders=false`. Do not change Stage 1 `ExitPolicy` to
mid-match exits. Park Stage 2 until fee-aware edge vs live/next-snapshot
Kalshi is demonstrated on stored in-play quotes.

## Evidence summary

| Criterion | Result |
| --- | --- |
| Literature supports mid-match modeling | Yes (Barnett/Clarke, Klaassen/Magnus line) — conceptual only |
| Offline set-loss labels from `set_scores` | Yes — helper `tennis.backtest.set_loss`; ~1.3k clean multi-set matches available remotely |
| Walk-forward offline baseline (no market) | Scaffold + unit tests; empirical comeback rate only |
| In-play Kalshi quotes in `tennis_market_snapshots` | **None** (0 mappings, 0 snapshots at research time) |
| Fee-aware ROI vs live/next-snapshot mid | **Not measurable** — blocked on missing in-play series |
| Edge survives fees | **Unproven** → default NO-GO |

## What is parked (T7.5-4)

- Mid-match / set-loss entry signals in `board` / `edges` / `execute`
- Any post-kickoff change to Stage 1 paper `ExitPolicy`
- Live enablement justified by set-loss research

Stage 1 pre-match paper measurement continues via
[`m75_paper_measurement.md`](m75_paper_measurement.md) (`paper --persist` →
`report`).

## Revisit when

1. Pilot of repeated post-kickoff snapshots for `KXATPMATCH` / `KXWTAMATCH`
   shows quote continuity (see [`m75_live_market_feasibility.md`](m75_live_market_feasibility.md)).
2. Offline set-loss baseline + fee-aware next-snapshot PnL shows positive
   expected edge after taker fees on a chronology-respecting window.
3. Owner explicitly re-opens Stage 2 (separate from Stage 1 paper go/no-go).

Until then: **NO-GO**.
