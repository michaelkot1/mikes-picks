# M7-R1 — Entry-timing sweep (archive paper)

**Status:** research complete (thin archive sample) — **not** owner-signed SPEC policy  
**Date:** 2026-07-26  
**Branch:** `cursor/m7-research-r1-r4`  
**Model:** `poisson-independent-v1-archive`  
**Live orders:** none

## Question

Does restricting entry by hours-to-kickoff beat unbounded first-signal or always-enter-at-T−ε on the settled candle archive?

## Method

CLI (no live orders):

```bash
uv run python -m signals research-entry \
  --model-version poisson-independent-v1-archive
```

Sweep configs (shared entry/exit thresholds from settings defaults):

| Label | Mode | Hours window |
| --- | --- | --- |
| `first_signal_unbounded` | first_signal | none |
| `first_signal_0_24h` | first_signal | [0, 24] |
| `first_signal_0_6h` | first_signal | [0, 6] |
| `first_signal_6_24h` | first_signal | [6, 24] |
| `window_1_12h` | window | [1, 12] |
| `always_late` | always_late | last pre-kickoff snapshot only |

## Results (2026-07-26 archive)

| Config | Trades | Net P&L | ROI | Exit vs hold Δ |
| --- | --- | --- | --- | --- |
| first_signal_unbounded | 8 | **-1.86** | -0.925 | +0.15 |
| first_signal_0_24h | 6 | -1.57 | -1.0 | 0.0 |
| first_signal_0_6h | 6 | **-1.54** | -1.0 | 0.0 |
| first_signal_6_24h | 6 | -1.57 | -1.0 | 0.0 |
| window_1_12h | 6 | -1.58 | -1.0 | 0.0 |
| always_late | 7 | -1.81 | -1.0 | 0.0 |

Hit rate was 0.0 on every row (same thin May-2026 candle window as M5/M6.5).

## Sensitivity / honesty

- Sample is tiny (6–8 trades). Rankings are **not** statistically meaningful.
- Candle fills are a weak proxy for live book depth/spread (see M5 recommendation).
- Tightening the window reduced gross loss slightly mainly by **dropping two losing early entries**, not by finding winners.
- `always_late` did **not** beat first-signal windows on this sample.

## Recommendation → SPEC.md §1 (provisional)

1. **Runtime default stays** `first_signal` with **unbounded** hours until owner signs (preserves M5 baseline comparability).
2. **Proposed owner default after sign-off:** `signal_entry_timing_mode=first_signal`, `signal_entry_min_hours_to_kickoff=0`, `signal_entry_max_hours_to_kickoff=24` (operationally sensible pre-game window).
3. **Research-best on this archive:** `[0, 6]` hours — record as sensitivity, not auto-adopt.
4. Do **not** prefer always-late on current evidence.

**TODO (owner):** pick unbounded vs 0–24h vs 0–6h and check the box in `TASKS.md` / `SPEC.md`.
