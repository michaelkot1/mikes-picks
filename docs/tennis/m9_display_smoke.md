# T-M9 display smoke notes

**Date:** 2026-07-27  
**Branch:** `cursor/t-m9-live-odds-display`  
**Launch:** `uv run python -m tennis.display` → http://localhost:8010

## Checklist

| Check | Result |
| --- | --- |
| One-command launch on port **8010** | Pass |
| `tennis_live_orders=false` banner | Pass |
| No order / execute UI | Pass |
| Model selector (registry) | Pass — default `tennis-elo-career-v1` |
| Side-by-side compare control | Pass — `(none)` + other versions |
| BUY primary / PASS secondary expanders | Pass |
| WATCH section for in-play | Pass |
| Phase badges PRE / LIVE / DONE | Pass (PRE on BUY, LIVE on WATCH) |
| Freshness timestamps (board / quotes / scores) | Pass |
| `status` + `set_scores` (no fake clock) | Pass |
| Secrets in browser | Pass — service-role server process only |

## Live counts (UTC 2026-07-27 ~23:01Z)

Assembled from Supabase without Kalshi re-pull (`Pull Kalshi snaps` off):

- **BUY:** 4  
- **WATCH:** 54  
- **PASS:** 20  
- **Train finished:** 3069  
- **model:** `tennis-elo-career-v1`  
- Sample BUY reasons: `conservative_edge=… >= min_edge=0.0300`  
- Sample WATCH reasons: `live_watch:no_prekickoff_snapshot`, `live_watch:…` with live `set_scores` JSON  

CLI cross-check (`assemble_board` against same DB): same 78 rows / 4 BUY / 54 WATCH / 20 PASS.

## Refresh behavior

- Default cadence control: **20s** (15–60 allowed).
- **Auto-refresh defaults off** — meta-refresh while a long Elo fit was running left the UI on “Assembling board…”; owner can enable after first paint.
- **Pull Kalshi snaps** defaults off for fast DB board; enable to call `snapshot-today` each load.
- Optional **Refresh slate** for LiveTennis status/scores (slower; needs API key).

## Pytest

```text
uv run pytest tests/tennis/test_model_registry.py \
  tests/tennis/test_live_edge_policy.py \
  tests/tennis/test_board_data.py \
  tests/tennis/test_display_imports.py \
  tests/tennis/test_signals_cli.py \
  tests/tennis/test_package_imports.py -q
# 46 passed
```

## Flags

- `tennis_live_orders` remained **false** throughout (settings + UI assert).
- No execute path wired into the display.

## Optional warm path

```bash
uv run python -m tennis.ops paper-demo
uv run python -m tennis.display
```
