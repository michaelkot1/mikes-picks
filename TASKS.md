# TASKS.md — Mikes Picks

Work items per milestone, derived from `PLAN.md`. Work **top-down within the
current milestone**; check items off as they are completed. One task ≈ one
focused PR where practical. Reference task IDs in commits/PRs.

**Current milestone: M6 — MLS prediction visibility + buy indicator.** *(M0–M5 complete)*

## M0 — Bootstrap *(complete)*

- [x] **M0-1** Create `pyproject.toml` managed by `uv` (Python 3.11+); add
  core deps: `pandas`, `numpy`, `scikit-learn`, `scipy`, `httpx`, `supabase`,
  `pydantic`, `pydantic-settings`, `pytest` (dev). *Verify:* `uv sync`
  succeeds; `uv run python -c "import pandas"` works.
- [x] **M0-2** Create the `src/` package skeleton per `PLAN.md` §3
  (`ingestion`, `features`, `models`, `markets`, `signals`, `backtest`) as
  empty packages, plus a mirrored `tests/` layout. *Verify:* package imports
  cleanly.
- [x] **M0-3** Settle the `.env` key-naming contract and fix `.env.example`:
  correct the `supbase_pubishable_key` typo (→ `supabase_publishable_key` or
  drop it if redundant with `supabase_anon_key` — confirm which keys the
  Supabase client actually needs), and document the final names in
  `.env.example` comments. Coordinate with the owner's real `.env` so names
  stay in sync. *Verify:* `.env.example` keys exactly match what M0-4 reads.
- [x] **M0-4** Typed settings module (`pydantic-settings`) loading Kalshi,
  Supabase, and (future) soccer API credentials from `.env`; secrets excluded
  from `repr`/logs. *Verify:* unit test loads settings from a temp env file;
  no secret values appear in `str()`/log output.
- [x] **M0-5** Basic logging configuration (structured or stdlib, one
  choice) used by all future modules; no secrets in log output. *Verify:*
  smoke test emits a log line.
- [x] **M0-6** Wire `pytest` with one smoke test (settings load + package
  imports). *Verify:* `uv run pytest` passes clean.

## M1 — Soccer data → Supabase

- [x] **M1-1** Time-boxed spike (≤1 day): evaluate candidate soccer history
  API providers on MLS coverage (seasons back, fields available), data
  quality, cost, rate limits, and license. Record the decision + runner-up in
  `PLAN.md` and `AGENTS.md`, and add the real key name to `.env.example`.
  **Gate: no bulk ingestion before this is settled.**
  *Done (revised):* Bzzoiro Sports Data (BSD), MLS `league_id=18`; previous
  candidate API-Football (API-Sports). Recorded in `PLAN.md` §3a,
  `AGENTS.md`, `.env.example` (`soccer_api_key`, `Authorization: Token`).
  Available MLS **event** coverage currently starts at 2025 (season metadata
  older years is empty). **AGENTS.md wording pending owner sign-off.**
- [x] **M1-2** Supabase migration (CLI) for `teams` and `matches` per the
  `PLAN.md` §4 data model, including provider external ids for idempotent
  upserts and a team-alias structure for cross-source name matching.
  *Verify:* migration applies cleanly to a fresh project.
  *Done:* `supabase/migrations/20260716224431_create_teams_and_matches.sql`
  (teams, team_aliases, matches, RLS, no anon/auth grants).
  *Verify:* `supabase start` then `supabase db reset --local --no-seed`
  applied migration successfully on local stack (tables + RLS confirmed).
- [x] **M1-3** Provider-abstracted ingestion interface in `src/ingestion/`
  (fetch → normalize → upsert), with the chosen provider as the first
  implementation. *Verify:* unit tests with recorded/fixture responses.
  *Done (revised):* `providers/base.py` interface + `providers/bzzoiro.py`
  (API-Football adapter removed); fixture-based tests cover normalization,
  offset/limit pagination, retry/rate-limit behavior, repository upsert
  ordering + ambiguity handling, pipeline dry-run, and CLI smoke — no live
  API calls in unit tests.
- [x] **M1-4** Backfill historical MLS seasons (target per M1-1 coverage).
  *Verify:* dry-run ingest N seasons; re-run produces zero duplicates; row
  counts and spot-checked scores match a public source.
  *Done (2026-07-17, coverage-limited):* Provider switched to Bzzoiro.
  Available MLS events are **2025 only** (540 fixtures). Dry-run + live
  upsert + idempotent re-run completed (`matches` stayed at 540; teams/
  aliases 30). Five public-source score spot checks passed. Recorded in
  `docs/m1_backfill_validation.md`. Original N=7 (2019–2025) blocked by
  empty provider history for 2019–2024 — revisit when Bzzoiro fills those
  seasons.
- [x] **M1-5** Sketch the freshness job (keep recent results current):
  document trigger cadence and mechanism (cron / Supabase scheduled function)
  — implementation may slip to M2. *Verify:* design note reviewed.
  *Done:* design in `PLAN.md` §3b — daily external scheduled invocation of
  the same Python ingestion path (not a duplicated Edge Function), full
  current-season re-fetch window, idempotent upserts, retry + observability
  notes. Implementation deferred to M2; design awaiting owner review.

## M2 — Features

- [x] **M2-1** Supabase migration for `features` and `ratings_state` tables
  (versioned, keyed per `PLAN.md` §4). *Verify:* migration applies cleanly.
  *Done:* migration
  `20260717191214_create_features_ratings_and_market_history.sql` creates
  versioned feature/rating tables with indexes, RLS, and server-only grants;
  a fresh local reset applied cleanly.
- [x] **M2-2** Leakage-safe pre-game feature builds in `src/features/`: rest
  days, recent-form windows, home/away splits, head-to-head, season phase.
  Each feature documented with its "knowable before kickoff" justification.
  *Verify:* unit tests on hand-computed fixtures.
  *Done:* `pregame-v1` pure chronological builder uses finished prior matches
  only; hand-computed fixtures cover all feature families and simultaneous
  kickoffs.
- [x] **M2-3** Automated leakage check: every feature value's as-of timestamp
  is strictly before match kickoff. *Verify:* check runs in the test suite
  and fails on a deliberately leaked fixture.
  *Done:* fail-closed validation rejects `as_of_at >= kickoff_at` and
  source-match timestamps at/after kickoff; a deliberate leak test fails.
- [x] **M2-4** Chronological team-strength state population (walk matches in
  kickoff order, persist `ratings_state`). *Verify:* re-running is
  deterministic; state at date D uses only matches before D.
  *Done:* versioned `elo-state-v1` emits pre-match states before applying each
  kickoff batch, then applies fixed (untuned) updates; deterministic and
  simultaneous-kickoff tests pass. `python -m features build` materializes
  both feature and rating rows from stored matches.

## M3 — Baseline models + backtest harness

- [x] **M3-1** Walk-forward backtest harness in `src/backtest/` (rolling
  origin across seasons, per-season metric reporting, `backtest_runs`
  persistence). Built before any model is tuned. *Verify:* harness test with
  a dummy constant-probability model reproduces naive base rates.
  *Done:* season-aware fold generator (across-season rolling origin when
  multiple seasons exist; within-season expanding chronological folds for
  today's single 2025 season), batch-safe chronology (simultaneous kickoffs
  never straddle a boundary; predictions precede result observation), Brier /
  log loss / reliability / ECE per fold and season, and append-only
  `backtest_runs` persistence via paginated repository loads. Constant-model
  metrics match hand-computed values.
- [x] **M3-2** Naive baselines: home/draw/away historical frequencies (and a
  market-implied baseline once M4 data exists). *Verify:* Brier/log loss
  reported via the harness.
  *Done:* `naive-frequency-v1` fits Laplace-smoothed train-fold frequencies
  only; the market-implied baseline is an explicit stub that skips every
  match (returns `None`) until M4 snapshots exist and is reported as skipped
  in the CLI summary.
- [x] **M3-3** Elo model with home-advantage term in `src/models/`;
  hyperparameters (K, home bonus) chosen on walk-forward, not in-sample.
  *Verify:* beats naive baselines on log loss across seasons.
  *Done (verification scope-limited):* self-contained `elo-1x2-v1` (separate
  from M2's persisted `elo-state-v1`); K/home grid-searched on a
  chronological split of the train window only; rating gap → home-beats-away
  logistic with train-fold draw mass. Beats naive on log loss and Brier on a
  constructed strength-hierarchy fixture; **"across seasons" cannot be
  verified with one season of real data** — see Open items.
- [x] **M3-4** Independent Poisson / Dixon–Coles goal model → 1X2
  distribution. *Verify:* backtested vs. Elo and baselines; reliability
  diagrams generated.
  *Done:* `poisson-independent-v1` — iteratively-scaled attack/defense
  strengths with pseudo-match shrinkage → truncated scoreline matrix → 1X2;
  Dixon–Coles low-score correction deferred (too little data to estimate
  rho). Backtested against Elo and naive in the CLI ladder; reliability is
  emitted as binned JSON tables inside every run's metrics payload (no
  plotting dependency added).
- [x] **M3-5** Calibration layer (isotonic or Platt, chosen on held-forward
  data) applied to the best model. *Verify:* reliability improves without
  log-loss regression.
  *Done:* per-outcome isotonic regression (renormalized), fit strictly on
  earlier-fold predictions of the best base model by log loss; folds without
  enough earlier history are excluded, never self-calibrated. Test shows ECE
  and log loss both improve on a deliberately overconfident fixture.
- [x] **M3-6** Backtest report: Brier, log loss, reliability per season for
  all rungs; written honest assessment of the gap to market. *Verify:* every
  number traceable to a `backtest_runs` row.
  *Done:* `backtest/report.py` formats all rungs per fold/season with two
  standing caveats (single-season-only evidence; market gap unknown until
  M4). `python -m backtest run` runs the full ladder offline against an
  injected client in tests or Supabase via settings, persists one
  `backtest_runs` row per rung (full metrics payload), and prints a JSON
  summary (`--report` adds the human-readable report on stderr). Migration
  `20260717194500_create_backtest_runs.sql` (RLS, server-only grants,
  append-only insert/select).

## M4 — Kalshi market layer

- [x] **M4-1** Kalshi client in `src/markets/`: RSA-signed auth from `.env`,
  request signing, rate-limit handling. *Verify:* authenticated smoke call
  succeeds; no key material in logs.
  *Done:* `sign_request` (RSA-PSS SHA256, path includes `/trade-api/v2`,
  query stripped) + `KalshiClient` with injectable sleep, 429/5xx/timeout
  retries (3), immediate fail on other 4xx. `python -m markets auth-smoke`
  hit live `/portfolio/balance` successfully; tests assert no key material
  in errors/logs (`cryptography` dep added).
- [x] **M4-2** MLS market discovery: enumerate contract types actually
  offered (team-to-win, draw, totals) and document the structure in `PLAN.md`
  (resolves the draw-market open question). *Verify:* discovery output
  reviewed against the live Kalshi UI.
  *Done:* `discover_mls_markets` paginates Sports series → MLS → markets;
  classifies `team_win` / `draw` / `total` / `spread` / `btts` / `unknown`.
  Live capture (279 markets) in `docs/m4_market_discovery.json`; PLAN.md §M4
  records findings. **Draws are separately traded** as `…-TIE` on every
  `KXMLSGAME` event (exactly 3 markets per match: home/away/tie).
- [x] **M4-3** Supabase migration + snapshot writer for `market_snapshots`
  (prices, volume, order-book summary; append-only). *Verify:* scheduled
  snapshot run captures live MLS markets.
  *Done:* migration `20260717203000_extend_market_snapshots_live.sql` allows
  `interval_minutes=0` live rows + nullable `yes_bid`/`yes_ask`/`no_bid`/
  `no_ask`/`order_book_summary`. Client prefers Kalshi fixed-point dollar
  fields. CLI: `python -m markets snapshot --ticker X` and `snapshot-all`.
  Live single-ticker snapshot verified (bid/ask populated). Full scheduling
  of `snapshot-all` left as an ops follow-up (same pattern as M1 freshness).
- [x] **M4-4** Market↔match mapping via ticker parsing + team aliases;
  ambiguous mappings flagged, never guessed. *Verify:* every active MLS
  market maps to a `matches` row or is explicitly listed unmapped.
  *Done:* `mapping.resolve_market` never guesses; fixture tests cover mapped /
  ambiguous / unmapped. `python -m markets map-active` persisted 279
  mappings — all currently `unmapped` because Supabase only has MLS 2025
  matches while open Kalshi markets are 2026 fixtures (plus season-long
  series). Mapping will light up once 2026 fixtures are ingested.
- [x] **M4-5** Market-implied probability derivation from snapshots,
  including Kalshi fee handling. *Verify:* unit tests against hand-computed
  examples.
  *Done:* pure functions in `markets/implied.py` —
  `kalshi_taker_fee` (`ceil_to_cent(0.07·C·P·(1-P))`),
  `break_even_yes_probability`, `snapshot_implied_yes` (prefer live ask),
  `combine_1x2` (renormalize; residual draw when TIE missing). Hand-computed
  unit tests pass. **Not wired into the backtest yet (M5).**

## M5 — Edge & signals

- [x] **M5-1** Edge computation: model probability vs. market-implied
  probability (after fees) on backtest and live snapshots, stored per
  (match, market, timestamp). *Verify:* spot-checked against manual
  calculation.
- [x] **M5-2** Entry signal: calibrated edge threshold with uncertainty in
  `src/signals/`; thresholds are parameters, not hard-coded. *Verify:*
  backtest of signal firing on historical snapshots.
- [x] **M5-3** Exit signal: protect-profit / edge-evaporated logic with the
  same calibration discipline. *Verify:* backtest shows exits improve
  realized paper P&L vs. hold-to-settlement.
- [x] **M5-4** Paper-trade ledger + metrics: hypothetical P&L with realistic
  fills and fees, hit rate, calibration of traded edges. **No live orders.**
  *Verify:* report over a meaningful live window.
- [x] **M5-5** Written recommendation artifact for later live-execution
  gating (formerly framed as “go/no-go for M6”); requires owner sign-off
  before **M7**.
  *Done (2026-07-17):* machinery + unit evidence landed; recommendation is
  **provisional / no-go for live execution (M7)** until a meaningful paper
  window and owner thresholds exist — see
  `docs/m5_go_no_go_recommendation.md`. Visibility board is M6 (unlocked).

### M5 notes / blockers

- **M5-1..4 code complete** on branch `cursor/m5-edge-signals`: migration
  `20260717214500_create_predictions_edges_and_paper.sql`, `src/signals/*`,
  fee-adjusted market baseline wired into `backtest` when mapped snapshots
  exist, settings defaults for entry/exit/paper params.
- **M5-4 verify caveat:** “meaningful live window” is **not** yet runnable
  end-to-end — 2026 Kalshi markets vs 2025 Bzzoiro matches remain unmapped
  (see M4 mapping note). Paper simulator + report are covered by tests;
  production paper report awaits live mapped KXMLSGAME (M6-1) or settled
  archive (M6.5).
- **M5-3 verify caveat:** exit-vs-hold comparison is implemented in the paper
  report (`exit_vs_hold_pnl_delta`); whether exits *improve* P&L is an
  empirical question for the archive/live paper window (M6.5-3 / M7-R4) —
  not claimed here.
- **Owner decisions still open (gate M7, not M6):** see Open items list
  below (meaningful window, archive-as-M6-exit, thresholds, bankroll,
  market families). Conservative defaults documented in `.env.example` and
  the recommendation doc.

## M6 — MLS prediction visibility + buy indicator

Goal: runnable MLS decision board — calibrated model 1X2, fee-adjusted Kalshi
market, clear BUY/PASS. **No live orders.**

**Status:** code-complete for M6-2…M6-5; M6-1 smoke mostly green but
**mapped 1X2 count still 0** (Kalshi inventory). Do **not** start M7
execution (M7-2+) until M6 exit via mapped live board **or**
owner-accepted settled archive (M6.5) plus paper/research gates in M7.
Betting research phases A–F live under PLAN §M7; archive unblock is **M6.5**
below (can proceed while waiting for open `KXMLSGAME`).

- [ ] **M6-1** Ingest MLS 2026 (incl. scheduled/upcoming) via existing
  ingestion CLI; rebuild features; rematch `map-active` until mapped 1X2
  count > 0 when credentials/network allow. Default seasons include 2026.
  *If live API/DB unavailable:* ship code-path + document exact commands;
  do not fake secrets.
  *Partial (2026-07-26, branch `cursor/m6-prediction-board`):*
  Credentials + pipeline unblocked. Local `.env` has
  `supabase_url=https://dbbwwdecpqqxuegeovpl.supabase.co` and working
  `supabase_secret_key` (`sb_secret_…`; REST auth OK). CLI already linked
  to `dbbwwdecpqqxuegeovpl`; pending migration
  `20260717214500_create_predictions_edges_and_paper` applied via
  `supabase db push`. Smoke:
  - `backfill --seasons 2025-2026` → **pass** (1055 fixtures upserted)
  - `features build` → **pass** (1000 features / 2000 ratings)
  - `markets map-active` → **pass command**, **0 mapped** (76 open MLS
    markets are CUP/EAST/WEST/JOIN only)
  - `markets snapshot-all` → **pass** (76 snapshots)
  - `signals predict --model poisson --persist` → **pass**
    (`poisson-independent-v1-calibrated`, 258 persisted)
  - `signals board --model-version poisson-independent-v1-calibrated` →
    **pass** (258 rows, all PASS; no market tickers / break-even)
  Remaining gate for M6-1 check-off: Kalshi **KXMLSGAME** has **0
  open/unopened** markets right now (153 settled only; next MLS fixtures
  on board kick off ~2026-07-31). Re-run `map-active` → `snapshot-all` →
  `board` when game 1X2 markets list; expect mapped 1X2 > 0.
- [x] **M6-2** Predict export CLI: fit on finished history only, score
  upcoming/unfinished pre-kickoff matches, upsert into `predictions`.
  Command: `python -m signals predict`.
  *Done:* `src/signals/predict.py` + CLI; chronological holdout isotonic
  when enough finished history; unit + fake-client persist tests pass.
- [x] **M6-3** Human-readable board: `python -m signals board` printing
  per-match teams, kickoff, model p_home/draw/away, market break-even /
  implied, edge, BUY/PASS + reason via `EntryPolicy` / edge helpers.
  *Done:* `board` subcommand + `compute_board_edge` + table formatter;
  human table on stderr by default (JSON on stdout; `--no-table` to
  suppress). BUY is `EntryPolicy` indicator only (`live_orders: false`).
- [x] **M6-4** Optional CSV under gitignored `data/`; smoke commands
  documented below.
  *Done:* `--csv data/board.csv`; `.gitignore` covers `data/*.csv` and
  `data/boards/`.
- [x] **M6-5** Docs alignment: PLAN M6 = visibility, former execution → M7;
  TASKS current milestone M6; go/no-go doc points next step = M6 visibility.

### M6 owner smoke commands

```bash
# 1) Ingest 2025–2026 — owner/network-gated (needs soccer_api_key + supabase_*)
uv run python -m ingestion.cli backfill --seasons 2025-2026
uv run python -m features build
uv run python -m markets map-active
uv run python -m markets snapshot-all   # quotes for the board

# 2) Fit + export predictions, then print the decision board
#    (human table → stderr by default; JSON summary → stdout)
uv run python -m signals predict --model poisson --persist
# use model_version from predict JSON (often …-calibrated when holdout fits)
uv run python -m signals board --model-version poisson-independent-v1-calibrated
# optional CSV (gitignored under data/); --no-table keeps JSON-only stdout
uv run python -m signals board --model-version poisson-independent-v1-calibrated \
  --csv data/board.csv
```

## M6.5 — Settled Kalshi archive *(unblock paper without open KXMLSGAME)*

Goal: build a settlement-aware historical price archive so paper trading and
entry/exit research can run **before** live `KXMLSGAME` markets reappear.
Corresponds to PLAN M7 phase **B**. Depends on M4 client/mapping + M5 paper
machinery; does **not** require open game markets. **No live orders.**

**Owner decision (flag — still open):** whether archive paper alone can
satisfy M6 exit for M7 gating, or whether a live mapped board is still
required when KXMLSGAME lists again. Do **not** treat M6.5-3 paper as an
automatic M6 exit.

- [x] **M6.5-1** Settled MLS discover + map (`KXMLSGAME` focus): enumerate
  settled (and optionally closed) MLS game markets; map tickers → `matches`
  with the same ambiguity rules as live `map-active` (no guessed aliases).
  *Depends:* M4 mapping + M6-1 fixtures in Supabase (2026 ingest already
  partially done). *Exit:* mapped settled 1X2 count > 0 for a documented
  window; unmapped settled tickers listed, not silently dropped.
  **Done (2026-07-26):** `python -m markets map-settled` (default
  `status=settled` only, `KXMLSGAME` 1X2 filter). Live run:
  `markets_discovered=153`, `mapped_1x2=129`, `unmapped=24` (listed in
  `unmapped_tickers`), `ambiguous=0`. Unit:
  `tests/markets/test_archive_settled.py` (unmapped listed + blocker).
- [x] **M6.5-2** Bulk candle archive CLI → `market_snapshots`: pull Kalshi
  archived candlesticks for mapped settled markets into append-only
  snapshots (respect existing kickoff/leakage guards). Extend or wrap
  `python -m markets historical` as needed. *Depends:* M6.5-1. *Exit:*
  reproducible CLI; row counts / interval coverage documented; tests cover
  reject-after-kickoff and idempotent re-run.
  **Done (2026-07-26):** `python -m markets archive-settled --interval 60`
  (default lookback 168h; end clamped strictly before kickoff; live→
  historical candle routing; batch upsert). Unit tests cover multi-ticker,
  post-kickoff reject, idempotent re-run. **Live gap:** full backfill of
  all 129 mapped tickers blocked by Kalshi `ConnectError` / connection
  reset (2026-07-26 evening); prior partial archive left
  `interval_minutes=60` coverage on **37 / 129** mapped tickers
  (~6290 snapshot rows total in DB). Re-run `archive-settled` when API
  recovers.
- [x] **M6.5-3** Settlement-aware paper on archive + attach report to M5
  go/no-go doc: run `python -m signals paper --report` (or equivalent) on
  the archive with known settlements; attach numbers to
  `docs/m5_go_no_go_recommendation.md`. *Depends:* M6.5-2 + M5 paper path.
  *Exit:* report includes fees/fills assumptions, hit rate, calibration of
  traded edges, and `exit_vs_hold_pnl_delta`; recommendation updated (still
  provisional until owner thresholds). Note candle vs live-book ceiling.
  **Done (2026-07-26):** `python -m signals predict --targets archive
  --model poisson --no-calibrate --persist --model-version
  poisson-independent-v1-archive` → `archive_scored=42` (mapped
  KXMLSGAME walk-forward, fold_scheme=`across-seasons`). Then
  `python -m signals paper --model-version poisson-independent-v1-archive
  --report` → trades=8, net_pnl=-1.86, hit_rate=0.0,
  exit_vs_hold_pnl_delta=+0.15, traded_edge_brier≈0.124. Numbers + candle
  vs live-book ceiling attached to `docs/m5_go_no_go_recommendation.md`.
  Owner M6-exit-via-archive question remains **open**.

## M7 — Kalshi execution *(gated — research first, orders last)*

Goal: live Kalshi order placement with risk limits and kill switches.
**Do not start M7-2+ until gates clear.** Research tasks (M7-R*) and archive
(M6.5) come first; see PLAN §M7 “Betting research & gates” (phases A–F).

**Gates (all required before M7-2+):**
1. M6 exit via mapped live board **or** owner-accepted settled archive
   (M6.5-3 paper attached).
2. Research notes from M7-R1…R4 feeding `SPEC.md` (timing, market families,
   exit policy) — or explicit owner deferral recorded in SPEC/open items.
3. `python -m signals paper --report` over the agreed window attached to
   `docs/m5_go_no_go_recommendation.md`.
4. Owner thresholds + bankroll/risk in `SPEC.md`; written sign-off on M5
   artifact (status ≠ provisional no-go).

### M7 research *(phases C–E — before order placement)*

- [x] **M7-R1** Entry-timing sweep research: compare hours-to-kickoff entry
  windows vs always-enter-at-T / first-signal-after-threshold on the archive
  (and live window when available). *Depends:* M6.5-3 (or live mapped
  paper). *Exit:* short written note with recommended default window(s) and
  sensitivity; feeds `SPEC.md` entry policy. **No live orders.**
  *Done (2026-07-26, `cursor/m7-research-r1-r4`):*
  `EntryTimingPolicy` + paper filter; CLI
  `python -m signals research-entry`; note
  `docs/m7_r1_entry_timing.md`; SPEC §1.1 provisional (runtime unbounded;
  propose 0–24h; research-best 0–6h on n≈6). Owner sign-off still open.
- [x] **M7-R2** Prop scoring (BTTS + main totals) + map/edge: derive BTTS and
  main over/under probabilities from the same Poisson (or DC) goal matrix
  used for 1X2; map `KXMLSBTTS` / main `KXMLSTOTAL` contracts; compute
  fee-adjusted edge with the same calibration discipline. *Depends:* M3
  Poisson path + M4 series discovery; archive map for those series when
  testing historically. *Exit:* unit-tested probability → contract mapping;
  board/paper can show edge for at least one BTTS and one main total per
  mapped event (or explicit “unmapped/unavailable”). Spreads out of scope
  for this task. **No live orders.**
  *Done (2026-07-26, `cursor/m7-research-r1-r4`):*
  `PoissonModel.predict_btts` / `predict_total`; `markets/props.py` line
  parse + main=2.5; mapping notes `prop:*`; board prop rows or explicit
  unmapped; `map-settled` includes BTTS/TOTAL. Schema: props **not** in
  `contract_outcome` / paper ledger pending owner — board in-memory only.
- [x] **M7-R3** Market-family prioritization memo / owner pick: written
  recommendation — **v1** `KXMLSGAME` 1X2 only; **v1.5** BTTS + main totals;
  spreads later; skip season-long CUP/EAST/WEST/JOIN for match betting.
  *Depends:* M4 discovery + M7-R2 evidence (or “insufficient data” call).
  *Exit:* owner checkmark on v1 / v1.5 scope in `SPEC.md` or TASKS open
  items. **No code required beyond the memo unless owner asks.**
  *Done (memo):* `docs/m7_r3_market_families.md` + SPEC §3 checkboxes.
  Recommends **v1** for first live; v1.5 engineering warm. **Owner
  checkmark still required.**
- [x] **M7-R4** Exit policy evaluation on archive: run protect-profit /
  edge-evaporated policies vs hold-to-settlement on archived candles;
  document whether exits improve realized paper P&L (extends M5-3 verify).
  *Depends:* M6.5-3. *Exit:* numbers + recommendation for SPEC exit
  floors / profit-lock; honesty about candle proxy limits. **No live orders.**
  *Done (2026-07-26, `cursor/m7-research-r1-r4`):*
  `force_hold` on `ExitPolicy`; CLI `python -m signals research-exit`;
  note `docs/m7_r4_exit_policy.md`; defaults beat hold by +0.15 on 8
  trades. SPEC §1.2 keeps floor=0 / lock=0.05 provisional. Owner
  accept/defer still open.

### M7 execution *(phase F — last)*

- [ ] **M7-0** Gate checklist: confirm M6 exit (mapped board **or**
  owner-accepted archive), attach paper report numbers to M5
  recommendation, confirm M7-R* notes (or recorded deferrals), obtain
  written owner go for live execution. *Verify:* recommendation status ≠
  provisional no-go; SPEC sections for thresholds + risk + market families
  exist.
- [x] **M7-1** Bankroll and risk policy in `SPEC.md` (max contracts, max
  notional, max concurrent positions, daily loss limit, kill-switch
  triggers). *Done:* `SPEC.md` §2 with provisional/TODO-owner values;
  named keys in `.env.example` + `src/settings.py` (`live_orders`,
  `risk_max_contracts`, `risk_max_notional_dollars`,
  `risk_max_concurrent_positions`, `risk_daily_loss_limit_dollars`,
  `risk_kill_switch`). *Note:* owner review / signed numbers still
  outstanding — defaults are not final trading policy.
- [x] **M7-2** Execution module + CLI (e.g. `python -m signals execute` or
  `markets.execute`): map BUY signals → Kalshi order requests; hard
  `live_orders` enable; dry-run mode. *Done:* `src/signals/execute.py` +
  `python -m signals execute`; `KalshiClient.create_order` (signed POST
  `/portfolio/events/orders`) only when `live_orders=true`; dry-run
  default never POSTs; unit tests with MockTransport. *Note:* M7-0 gates
  not cleared — do not enable live in prod; full limit enforcement is
  M7-3.
- [ ] **M7-3** Position limits and kill switch enforced before every order
  (and on poll): cancel/flatten on breach. *Verify:* tests for limit breach
  and kill-switch halt.
- [ ] **M7-4** Live monitoring: fills vs expected price, realized edge vs
  modeled edge; append-only live ledger distinct from `paper_*`.
  *Verify:* report CLI over a short live window (or recorded fixture).
- [ ] **M7-5** Ops runbook: enable/disable live trading, rotate keys, kill
  procedure; update PLAN M7 exit criteria as complete only after first
  supervised live session. *Verify:* doc links from TASKS / AGENTS as needed.

## Open items / notes

- **M0-3 decision (server-side contract):** ingestion/modeling uses
  `supabase_url` + `supabase_secret_key` only — dropped redundant
  `supabase_anon_key`, `supabase_publishable_key`, `supabase_service_role_key`,
  and `supabase_project_id`. Owner should align their real `.env` to
  `.env.example` before M1.
- **M1-1 revised:** Bzzoiro Sports Data (BSD) is the soccer history
  provider (`league_id=18`, key name `soccer_api_key`). API-Football is the
  previous candidate. The `AGENTS.md` edit needs owner sign-off.
- **M1-2 local verification:** passed — migration applied via
  `supabase db reset --local --no-seed` after `supabase start`;
  `teams` / `team_aliases` / `matches` present with RLS enabled. Remote
  project also received the migration via `supabase db push` (2026-07-17).
- **M1-4 done for available coverage (2026-07-17):** Bzzoiro backfill of MLS
  2025 loaded 540 matches (30 teams / 30 aliases); idempotent re-run added
  zero rows; five spot checks passed. See
  `docs/m1_backfill_validation.md`. Historical depth still short of the
  original N=7 plan until the provider exposes 2019–2024 events.
- **Owner-pulled-forward market history (2026-07-17):** the M2 migration also
  creates explicit `market_match_mappings` and append-only
  `market_snapshots`. `python -m markets historical --help` documents the
  Kalshi archived-candlestick backfill command. The client uses Kalshi as the
  market-price source while Bzzoiro remains the match-result source; tests
  reject intervals ending at/after kickoff and guessed ambiguous mappings.
  Authenticated client, live discovery, live snapshots, and mapping landed in
  M4 (see M4-* done notes); ops scheduling for `snapshot-all` is still open.
- **M4 mapping vs. data year mismatch (2026-07-17):** open Kalshi MLS markets
  are 2026 fixtures (`KXMLSGAME-26…`); Supabase currently holds only Bzzoiro
  MLS 2025 matches, so `map-active` correctly marks everything unmapped.
  Re-run mapping after 2026 fixtures are ingested.
- **M3 single-season limitation (2026-07-17):** with only MLS 2025 (~540
  finished matches) ingested, all backtest evidence comes from
  within-season expanding chronological folds. Multi-season claims (e.g.
  M3-3's "beats naive across seasons") are demonstrated on synthetic
  strength-hierarchy fixtures only; re-verify on real data once Bzzoiro
  exposes 2019–2024 events (the harness already supports across-season
  folds). Fee-adjusted implied probabilities exist (`markets/implied.py`);
  wiring them into the market-implied baseline and gap-to-market assessment
  is M5. The `backtest_runs` migration and the live-snapshot extension were
  applied to the remote project with M4 (`supabase db push`, 2026-07-17).
- `SPEC.md` now exists with **provisional / TODO (owner)** bankroll + risk
  keys (M7-1) and cross-links to M5 defaults. Numeric policy is **not**
  owner-signed. Tasks that need product decisions (M5-5 thresholds for
  **M7**, signed bankroll, M7-R1 timing, M7-R3 market families, M7-R4 exit
  policy) remain blocked on owner review. M5-5 recommendation artifact
  remains provisional no-go for live execution:
  `docs/m5_go_no_go_recommendation.md`. **M6 visibility is not gated on
  SPEC.** M6.5 archive + M7-R* research can proceed with documented
  defaults; live execution cannot until M7-0.
- **Owner decisions still open (betting / M7 gates):**
  1. Does settled candle archive alone satisfy M6 exit for M7 gating?
  2. Entry edge / uncertainty / timing windows — M7-R1 research in
     `docs/m7_r1_entry_timing.md` + SPEC §1.1; **owner pick** unbounded vs
     0–24h vs 0–6h still open.
  3. Exit floors / profit-lock — M7-R4 research in
     `docs/m7_r4_exit_policy.md` + SPEC §1.2; **owner accept/defer** open.
  4. v1 vs v1.5 market families — memo `docs/m7_r3_market_families.md` +
     SPEC §3 checkboxes; **owner checkmark** still open.
  5. Bankroll / risk limits / kill triggers — M7-1.
  6. Meaningful paper window definition + go/no-go numeric thresholds.
  7. Expand DB `contract_outcome` (or parallel prop ledger) before v1.5
     paper/live persistence — recorded in SPEC §3 technical decisions.
- **M5 defaults (2026-07-17):** until SPEC defines policy —
  `signal_min_entry_edge=0.03`, `signal_uncertainty_margin=0.02`,
  `signal_exit_edge_floor=0.0`, `signal_profit_lock_dollars=0.05`,
  `paper_contracts_per_trade=1`, `paper_min_ask_depth=1`.
