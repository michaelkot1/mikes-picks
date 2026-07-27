# T-M9 live / post-kickoff edge policy

**Date:** 2026-07-27  
**Status:** adopted  
**Milestone:** T-M9

Pre-match Stage 1 edge assumes quotes and model P are **pre-kickoff**.
In-play Kalshi mids and post-start scorelines change the meaning of edge.
The live display must not silently present a live mid vs a pre-match model
as a fresh Stage 1 BUY.

## Phases

| Phase | When | Trade signal |
| --- | --- | --- |
| `pre_kickoff` | `now < kickoff_at` and status in scheduled / upcoming (not finished/retired) | Full BUY / PASS from `compute_board_edge` + `EntryPolicy` |
| `in_play` | `now >= kickoff_at` **or** status is `live` / `in_progress`, and not finished | Show model P, live mid (informational), set scores; **never BUY**. Decision is `WATCH` (frozen pre-kickoff edge numbers when a pre-kickoff snapshot exists) |
| `finished` | status finished / retired / walkover / cancelled / completed, or winner set | Show outcome context; **suppress BUY** → `PASS` with finished reason |

## Exact rules (implemented in `tennis.signals.live_edge_policy`)

1. **Classify** with `classify_match_phase(now, kickoff_at, status)`.
2. **Score** Stage 1 edge only from the latest snapshot with
   `observed_at < kickoff_at` via existing `compute_board_edge` /
   `EntryPolicy` (unchanged math).
3. **Apply policy** with `apply_live_edge_policy(...)`:
   - `pre_kickoff` → leave BUY/PASS as computed.
   - `in_play` → force `decision=WATCH`; keep model P / pre-kickoff
     break-even / edge fields when available; attach live mid as
     informational (`live_break_even`); reason prefix
     `live_watch:` (or `live_watch:no_prekickoff_snapshot`).
   - `finished` → force `decision=PASS`; reason prefix `finished:`.
4. UI badges must match the phase (`PRE`, `LIVE`, `DONE`).

## Out of scope

- No point-by-point model, no match clock.
- No Stage 2 mid-match entry (T-M7.5 NO-GO).
- Does not enable `tennis_live_orders`.
