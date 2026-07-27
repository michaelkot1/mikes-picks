# T-M3 walk-forward notes (2026-07-26)

Binary match-winner ladder under `src/tennis/backtest/` and
`src/tennis/models/`. No MLS 1X2 / Poisson imports.

| Rung | Version | Module |
| --- | --- | --- |
| Constant (harness check) | `tennis-constant-v1` | `models/constant.py` |
| Rank / points | `tennis-rank-baseline-v1` | `models/rank.py` |
| Career Elo | `tennis-elo-career-v1` | `models/elo.py` + `features/ratings.py` |
| Surface Elo | `tennis-elo-surface-v1` | same |
| WElo | `tennis-welo-v1` | same (set-fraction actual) |
| Logistic | `tennis-logistic-v1` | `models/logistic.py` |
| + isotonic | `…+isotonic-v1` | `backtest.harness.calibrate_run` |
| Market stub | `tennis-market-implied-v1` | `models/market.py` (skips until T-M4) |

**Fold scheme:** within-season expanding when history is thin (~2026-04+);
across-seasons when multiple seasons exist. Same-start batches predict
before `observe`.

**Leakage:** Elo/WElo never update with the match being predicted;
calibration fits only on strictly earlier folds.

**Persistence:** `tennis_backtest_runs` migration applied remotely
2026-07-26.

**Honest ceiling:** synthetic fixture ladder confirms wiring and
non-leakage; live-season Elo-vs-rank / WElo bake-off still needs
populated `tennis_matches` + rankings (`LIVETENNIS_API_KEY` / slate
ingest).
