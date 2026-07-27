# T7.5-1 — Literature + Kalshi in-play feasibility

**Date:** 2026-07-27  
**Branch:** `cursor/t75-set-loss-research`  
**Scope:** Research only. No production trading hooks.

## Prediction framing

| Dimension | Choice |
| --- | --- |
| Stage 1 target | Pre-match binary match winner (unchanged) |
| Stage 2 research target | Mid-match win probability conditional on set score (esp. **lost set 1**) |
| Decision use case | Would feed a *future* live entry only if fee-aware edge vs Kalshi survives — **not** wired today |

## Literature (brief)

Point-/game-/set-state models for tennis-in-progress are well established:

1. **Barnett & Clarke** — recursive / spreadsheet models for P(win | current
   score); serving stats update as the match progresses.
   https://doi.org/10.1093/imaman/dpi001  
   (also: *Predicting a tennis match in progress*, OR Insight, 2011 —
   https://doi.org/10.1057/ori.2011.7)
2. **Klaassen & Magnus** — in-play forecasting and point IID evidence (classic
   EJOR / JASA line cited in `TENNIS_PLAN.md` §8).
3. **Project stance (`TENNIS_PLAN.md` §8 item 8):** literature supports the
   *possibility* of mid-match models; **Kalshi set-loss ROI is unproven** until
   this milestone shows otherwise.

Accuracy ceilings for completed-match prediction (~70%, Wilkens 2021) still
apply; live markets are typically even tighter after fees.

## What our stack can observe today

### Match outcomes / set scores (offline OK)

Remote Supabase (spot-check 2026-07-27):

| Table / filter | Count (approx.) |
| --- | --- |
| `tennis_matches` | ~3111 |
| completed with `set_scores` (≥2 sets) | ~1568 |
| clean multi-set + winner (no retirement/WO) | ~1306 usable for set-loss labels |

`set_scores` shape (normalized): `[{"set": 1, "a": 6, "b": 4}, ...]`.
Enough for an **offline** first-set-loss → match-winner dataset (see
`tennis.backtest.set_loss`).

### Kalshi in-play quotes (blocker)

| Table | Rows (spot-check) |
| --- | --- |
| `tennis_market_match_mappings` | **0** |
| `tennis_market_snapshots` | **0** |

Implications:

- We **cannot** currently verify whether `KXATPMATCH` / `KXWTAMATCH` YES quotes
  continue updating after scheduled start from *stored* data.
- Ops snapshot CLI (`tennis.markets snapshot-today`) is designed for the
  **today-only** slate; Stage 1 paper/edge paths **ignore post-kickoff
  snapshots** by design (`PaperSimulator` / `ExitPolicy` skip
  `observed_at >= kickoff`).
- There is no in-repo cadence of mid-match poll → append that would build an
  in-play quote series even if Kalshi keeps markets open.

**Honest feasibility:** literature says mid-match modeling is possible;
**project evidence for Kalshi in-play liquidity / quote continuity is
insufficient** until mappings + repeated post-kickoff snapshots exist for a
sample of matches.

## Today-only ops vs Stage 2 research

| Concern | Contract |
| --- | --- |
| Live/ops data paths | Today-only (slate/execute = exact UTC today; map/board/edges use today∪today+1). Do **not** loosen. |
| Stage 2 research | Historical backfill / finished `set_scores` + offline helpers under `src/tennis/backtest/`. Never default board/execute to `--all-open`. |
| Stage 1 ExitPolicy | Pre-kickoff exits only — do not retarget to mid-match exits here. |

## Sampling plan if/when revisiting in-play quotes

1. Map today's matches; snapshot on a fixed cadence (e.g. every 2–5 min) from
   pre-start through match end for a small pilot set.
2. Join `observed_at` to `scheduled_start_at`; count post-kickoff rows with
   non-null bid/ask.
3. Document gaps (null books, halted markets, settlement-only).
4. Only then attempt fee-aware edge vs next snapshot (T7.5-3).

Until that pilot exists, treat Kalshi in-play feasibility as **unknown /
unsupported by stored data**.
