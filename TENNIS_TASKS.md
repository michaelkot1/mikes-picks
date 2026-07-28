# TENNIS_TASKS.md — Mikes Picks Tennis Vertical

Work items per milestone, derived from `TENNIS_PLAN.md`. Work **top-down
within the current milestone**; check items off as they are completed.
One task ≈ one focused PR where practical. Reference task IDs in
commits/PRs.

This vertical is **parallel to** MLS (`TASKS.md`) — do not check off
soccer tasks here, and do not implement tennis by mutating soccer
tables/models.

**Current focus: post–T-M9 follow-ups** (T-M9 display + card-first polish
landed; live orders remain off). Bake-off snapshot for **2026-07-27** is
stored — **partial scoring in progress** (**91 / 268** scored after day
backfill; ~177 still unscored; market mid sparse). Re-run review as more
finish per `docs/tennis/bakeoff_2026-07-27.md`. Board shows winner vs model
correct/missed plus Freeze today / Refresh results (+ optional Auto-refresh).
Board face stays switchable until review picks a primary.

## T-M0 — Bootstrap

- [x] **T0-1** Settle tennis `.env` key-naming contract and document in
  `.env.example` (redacted): `LIVETENNIS_API_KEY` for LiveTennisAPI
  (primary; replaced API-Tennis); note Matchstat RapidAPI fallback keys
  as future optional. Coordinate with owner’s real `.env`. *Verify:*
  names match what settings will read; no secrets committed.
- [x] **T0-2** Extend typed settings (`pydantic-settings`) for tennis
  API credentials with the same secret-redaction rules as Kalshi /
  Supabase. *Verify:* unit test loads from a temp env file; secrets
  absent from `repr` / logs.
- [x] **T0-3** Create `src/tennis/` package stubs per `TENNIS_PLAN.md`
  §3 (`ingestion`, `features`, `models`, `markets`, `signals`,
  `backtest`) plus mirrored `tests/tennis/`. *Verify:* imports cleanly
  under `uv run`.
- [x] **T0-4** Provider **trial smoke test** (manual or scripted,
  gated on key presence): originally API-Tennis; **switched to
  LiveTennisAPI** (`smoke_livetennis`) after API-Tennis auth failure.
  Notes in `docs/tennis/m1_livetennisapi_notes.md`. *Gate: no bulk
  ingestion before live smoke passes.* *Verify:* smoke exits 0 with
  key; skips cleanly without key.
- [x] **T0-5** Kalshi tennis **discovery spike**: list open markets for
  `KXATPMATCH` and `KXWTAMATCH` via existing `KalshiClient` pagination;
  write artifact `docs/tennis/m4_market_discovery.json` (or dated
  equivalent) with series, sample event tickers, and `yes_sub_title`
  examples. *Verify:* artifact committed with redacted/no secrets;
  documents event pattern like `KXATPMATCH-26JUL27GIRHEW`.
- [x] **T0-6** Player alias / name-match **design note** (no full
  implementation yet): how provider names, Kalshi `yes_sub_title`,
  and abbreviations will reconcile; ambiguity policy (flag, don’t
  guess). Record in `docs/tennis/` or a short section pointer in
  `TENNIS_PLAN.md`. *Verify:* design reviewed; open questions listed.
- [x] **T0-7** Wire at least one tennis-scoped pytest smoke (settings +
  package import). *Verify:* `uv run pytest tests/tennis` passes.

## T-M1 — Tennis data → Supabase

- [x] **T1-1** Confirm provider decision in practice. Update
  `TENNIS_PLAN.md` §3a if trial findings change cost/coverage.
  *Verify:* decision note dated.
  → `docs/tennis/m1_provider_decision.md` (2026-07-26 **updated**):
  **LiveTennisAPI primary** after API-Tennis `cod=1004`; Matchstat
  remains optional fallback. Live smoke pending `LIVETENNIS_API_KEY`.
- [x] **T1-2** Supabase migration(s) for core tennis tables:
  `tennis_players`, `tennis_player_aliases`, `tennis_matches`,
  `tennis_rankings` (RLS / server-only grants consistent with MLS
  hygiene). *Verify:* applies on remote Supabase (owner: no Docker /
  local `supabase db reset`).
  → SQL in
  `supabase/migrations/20260726220000_create_tennis_core_tables.sql`.
  **Verified 2026-07-26** via remote project MCP (`user-supabase-kalshi`):
  migration `create_tennis_core_tables` applied; RLS on; `service_role`
  insert OK; `anon` select denied.
- [x] **T1-3** Provider-abstracted ingestion interface under
  `src/tennis/ingestion/` (fetch → normalize → upsert) with
  LiveTennisAPI as primary implementation. *Verify:* fixture-based
  unit tests; no live API in CI.
- [x] **T1-4** Historical backfill for in-scope Kalshi-relevant singles
  (season range from T0-4 findings). *Verify:* dry-run + idempotent
  re-run; spot-check scores vs a public source; write
  `docs/tennis/m1_backfill_validation.md`.
  → **Re-blocked on provider switch (2026-07-26):** fixture dry-run +
  idempotent upsert tests pass against LiveTennisAPI fixtures. Live
  `--allow-live` backfill + public spot-check pending owner
  `LIVETENNIS_API_KEY` (Basic plan). Prior API-Tennis key failure
  archived in `docs/tennis/t0_api_tennis_smoke_notes.md`.
  → **Ops default (2026-07-27):** use Kalshi-first slate ingest
  (`python -m tennis.ingestion slate --allow-live`), not full-season
  `--seasons 2026` backfill. See `docs/tennis/m1_slate_ingest_ops.md`.
  Partial history: `backfill --from/--to`.
- [x] **T1-5** Freshness job design (cadence, re-fetch window,
  observability) — implement or defer explicitly. *Verify:* design in
  `TENNIS_PLAN.md` or `docs/tennis/`.
  → Design in `docs/tennis/m1_freshness_design.md`; scheduler **deferred**.
- [x] **T1-6** Owner decision: Challenger / ITF inclusion for Elo depth
  / Kalshi coverage. *Verify:* recorded under Open Questions / plan.
  → **Kalshi-first (2026-07-26):** must predict any tennis game on
  Kalshi today; not artificially Tour-only. Ingest ATP/WTA singles +
  Challenger Men Singles; ITF deferred until Kalshi lists it
  (`TENNIS_PLAN.md` §7).

## T-M2 — Features

- [x] **T2-1** Migration for `tennis_features` and
  `tennis_ratings_state` (versioned). *Verify:* local migration applies.
  → SQL in
  `supabase/migrations/20260726230000_create_tennis_features_and_ratings.sql`
  (remote apply = owner residual QA).
- [x] **T2-2** Leakage-safe pre-match feature builds: ranking gaps,
  surface, H2H, recent form, rest/days since last match, set-win rates
  from prior matches only. Document “knowable before start” for each.
  *Verify:* hand-computed fixture tests.
  → `src/tennis/features/builder.py`; tests in
  `tests/tennis/test_features_builder.py`.
- [x] **T2-3** Automated leakage check: feature `as_of` strictly before
  match start. *Verify:* deliberate leak fixture fails the suite.
  → `src/tennis/features/validation.py`; fail-closed before upsert.
- [x] **T2-4** Chronological Elo state population (career Elo first);
  surface Elo state as a versioned follow-on in the same milestone if
  capacity allows. *Verify:* deterministic rebuild; state at T uses only
  matches before T.
  → Career Elo in `src/tennis/features/ratings.py`; surface Elo completed
  in **T3-4** (`tennis-elo-surface-v1`).
- [x] **T2-5** Retirement / walkover handling policy encoded in feature
  + rating updates (exclude vs. count as loss — pick one, test it).
  *Verify:* fixtures cover retired matches.
  → **Exclude** from Elo + form/H2H/set-win (`src/tennis/features/policy.py`).

## T-M3 — Baseline models + walk-forward

- [x] **T3-1** Walk-forward backtest harness for binary match winner
  (`src/tennis/backtest/`) with Brier / log loss / reliability; persist
  `tennis_backtest_runs`. *Verify:* constant-probability dummy model
  metrics match hand computation.
  → `src/tennis/backtest/{harness,metrics,repository}.py`; migration
  `supabase/migrations/20260727010000_create_tennis_backtest_runs.sql`
  (remote apply via MCP 2026-07-26). Tests:
  `tests/tennis/test_backtest_harness.py`.
- [x] **T3-2** Rank / ranking-points baseline. *Verify:* reported via
  harness.
  → `src/tennis/models/rank.py` (`tennis-rank-baseline-v1`).
- [x] **T3-3** Career Elo (538-style K schedule). *Verify:* beats rank
  baseline on log loss / Brier on walk-forward (or document failure
  honestly).
  → `src/tennis/models/elo.py` `CareerEloModel`; sequential `observe`
  after same-start batch; synthetic walk-forward comparable to rank
  (no catastrophic regression). Live season bake-off pending data.
- [x] **T3-4** Surface Elo. *Verify:* compared to career Elo by surface
  strata.
  → `EloConfig.surface()` / `SurfaceEloModel`
  (`tennis-elo-surface-v1`); strata in `state_payload.surface`.
- [x] **T3-5** WElo (scoreline-weighted). *Verify:* ladder comparison
  vs Elo / surface Elo.
  → `WEloModel` / `EloConfig.welo()` (`tennis-welo-v1`); set-fraction
  actual from clean `set_scores`; retirements excluded via policy.
- [x] **T3-6** Calibrated logistic or LightGBM challenger on leakage-safe
  features; calibration fit on held-forward folds only. *Verify:*
  reliability improves without catastrophic log-loss regression.
  → sklearn `LogisticFeatureModel` (`tennis-logistic-v1`); isotonic via
  `calibrate_run` (earlier folds only). No lightgbm dependency added.
- [x] **T3-7** Market baseline stub that becomes active once T-M4
  snapshots exist; always report edge vs Kalshi mid when data present.
  *Verify:* harness skips cleanly before snapshots; compares after.
  → `src/tennis/models/market.py` returns `None` without snapshot map.

## T-M4 — Kalshi tennis discovery / map / snapshot

- [x] **T4-1** Tennis discovery CLI/module wrapping `KalshiClient`
  (`KXATPMATCH`, `KXWTAMATCH`); refresh
  `docs/tennis/m4_market_discovery.json`. *Verify:* pagination stable;
  group-by-event documented.
  → `src/tennis/markets/discovery.py` + `python -m tennis.markets discover`;
  artifact documents group-by-event; map/snapshot default today-only.
- [x] **T4-2** Snapshot persistence for tennis markets (tennis-prefixed
  or sport-discriminated shared table — decide and migrate). *Verify:*
  idempotent snapshot tests with fixtures.
  → Decision: tennis-prefixed `tennis_market_*` tables
  (`20260727043753_create_tennis_market_tables.sql`);
  `TennisMarketRepository.append_live_snapshots` idempotent.
- [x] **T4-3** Market ↔ `tennis_matches` mapping using
  `tennis_player_aliases` + Kalshi `yes_sub_title`; ambiguous →
  unmapped. *Verify:* fixture cases for clear match, ambiguous, and
  missing alias.
  → `src/tennis/markets/mapping.py`; fixtures in
  `tests/tennis/test_market_mapping.py`.
- [x] **T4-4** Fee-aware market-implied probability helper for binary
  tennis contracts (confirm against `TENNISMATCH.pdf` notes).
  *Verify:* unit tests for mid / break-even math.
  → Reuses `markets.implied` 7%; `binary_implied_player_a_wins`;
  fee PDF gap noted in `docs/tennis/m4_fee_implied.md`.
- [x] **T4-5** Defer props/futures: document secondary series (if any)
  as out-of-scope for v1 mapping. *Verify:* discovery classifier marks
  them non-primary.
  → `docs/tennis/m4_secondary_series.md`;
  `classify_tennis_contract` → `is_primary=False`.

## T-M5 — Edge & paper signals

- [x] **T5-1** Edge computation: model P(win) vs fee-adjusted Kalshi
  mid; persist edge observations. *Verify:* unit tests with synthetic
  quotes.
  → `src/tennis/signals/edge.py`; tables `tennis_predictions` /
  `tennis_edge_observations`; `tests/tennis/test_signal_edge.py`.
- [x] **T5-2** Paper ledger for tennis (reuse MLS paper patterns;
  separate tennis-prefixed tables). *Verify:* replay test on
  fixture window.
  → `tennis_paper_trades` / `tennis_paper_fills`; replay freeze
  **2026-07-19 UTC**; `tests/tennis/test_paper_replay.py`.
- [x] **T5-3** Paper report CLI + go/no-go writeup
  `docs/tennis/m5_go_no_go_recommendation.md`. *Verify:* report runs
  on empty and non-empty ledgers; recommendation is explicit.
  → `python -m tennis.signals edges|paper|report`; first paper model
  **`tennis-elo-career-v1`**; recommendation **NO-GO**.
- [x] **T5-4** **No live orders** in this milestone — assert execute
  paths remain disabled for tennis. *Verify:* no execute subcommand;
  CLI `live_orders: false`.
  → Ops edges default **today-only** (UTC); `--all-open` opt-in.

## T-M6 — Board / buy indicator *(optional)*

- [x] **T6-1** Score upcoming mapped matches with best calibrated
  pre-match model. *Verify:* predictions upsert for scheduled matches
  only from finished-history fits.
  → `_run_board` in `src/tennis/signals/cli.py`: fits `CareerEloModel`
  on all finished `tennis_matches`, scores only today-scheduled mapped
  matches, upserts via `TennisSignalRepository.upsert_predictions()`
  when `--persist`.
- [x] **T6-2** Board CLI (table + JSON): players, start, model P,
  market break-even, BUY/PASS via policy thresholds (indicator only).
  *Verify:* smoke command documented in this file when implemented.
  → `python -m tennis.signals board` subcommand; human table on stderr,
  JSON on stdout; `TennisBoardRow` + `format_board_table` in
  `src/tennis/signals/report.py`; `compute_board_edge` in
  `src/tennis/signals/edge.py` (relaxes `predicted_at <= observed_at`
  for fresh-fit vs live quote). `EntryPolicy` BUY/PASS with reason.
  **Smoke:**
  ```
  uv run python -m tennis.signals board --today 2026-07-27
  uv run python -m tennis.signals board --help
  ```
- [x] **T6-3** Optional CSV under gitignored `data/`. *Verify:* path
  gitignored.
  → `--csv data/boards/tennis_board_2026-07-27.csv`; `data/boards/` in
  `.gitignore`.

## T-M7 — Gated live execution

- [x] **T7-1** Owner decision: shared vs tennis-only bankroll / risk
  limits. Record in `TENNIS_PLAN.md` Open Questions → Decisions.
  → Provisional: tennis-separate `tennis_live_orders` (default false);
  owner still must confirm bankroll pool before live.
- [x] **T7-2** Wire tennis into risk guards / kill switches (reuse MLS
  patterns; separate enable flag e.g. `tennis_live_orders=false`).
  *Verify:* unit tests for limit breaches.
  → `src/tennis/signals/execute.py`; settings + `.env.example`;
  kill / max contracts / max notional mirrored from MLS `submit_orders`.
- [x] **T7-3** Dry-run execute path against Kalshi tennis tickers.
  *Verify:* no real orders; ledger/audit shape reviewed.
  → `python -m tennis.signals execute` (exact UTC today default;
  `--all-open` opt-in). Dry-run never calls `create_order`.
- [x] **T7-4** Ops notes for enable/disable, key rotation, kill
  (`docs/tennis/` or pointer to shared ops runbook section).
  *Verify:* checklist exists before any live flag flip.
  → `docs/tennis/m7_ops_checklist.md` (points at M5 NO-GO).
- [x] **T7-5** Live enable only after paper gates + explicit owner
  sign-off. *Verify:* written approval recorded; default remains off.
  → Default remains `tennis_live_orders=false`; live flip blocked on
  owner sign-off + paper gate clear (documented in ops checklist).
  **Not enabled.**

## T-M7.5 — Set-loss / live second stage *(research)*

- [x] **T7.5-1** Literature + Kalshi live-market feasibility note
  (what series/tickers update in-play, if any). *Verify:* short doc in
  `docs/tennis/`.
  → `docs/tennis/m75_live_market_feasibility.md` — literature cites OK;
  stored `tennis_market_snapshots` empty → in-play quote continuity
  **unverified**. Today-only ops vs historical research called out.
- [x] **T7.5-2** Offline mid-match / set-loss dataset and baseline
  model (no production trading). *Verify:* walk-forward metrics only.
  → `src/tennis/backtest/set_loss.py` + `tests/tennis/test_set_loss.py`
  (first-set-loss labels + expanding comeback-rate baseline). **No**
  Kalshi price join (blocked on empty mappings/snapshots). Not wired to
  board/execute.
- [x] **T7.5-3** Compare to live or next-snapshot Kalshi prices after
  fees; honest ROI assessment. *Verify:* go/no-go artifact; **default
  no-go** unless edge survives.
  → `docs/tennis/m75_go_no_go.md` — **NO-GO**; fee-aware live ROI not
  measurable without in-play snapshot series.
- [x] **T7.5-4** If no-go, leave Stage 2 parked; do not couple into
  T-M7 live path.
  → Stage 2 parked; no execute/ExitPolicy coupling. Stage 1 paper
  measurement path documented in `docs/tennis/m75_paper_measurement.md`
  (+ ops checklist cadence).

## T-M8 — Paper-live demo / measurement

Paper-demo only. **Do not** enable `tennis_live_orders`. Career Elo
board vs Kalshi mid is the demo signal; review all persisted
predictions vs outcomes (calibration vs market > raw accuracy).

- [x] **T8-1** Add milestone T-M8 to `TENNIS_PLAN.md` / this file;
  light pointer in `agents/tennis_agent.md` to the paper-live demo
  path. *Verify:* exit criteria state paper-demo only; live flag stays
  false.
- [x] **T8-2** One-command ops wrapper for **today UTC**: slate →
  map-active → snapshot-today → board `--persist` (optional CSV under
  `data/boards/`) → paper `--persist` (+ report). Fail clearly if
  Kalshi / LiveTennis keys missing; print counts (markets, mapped,
  unmapped, board rows, predictions upserted).
  *Verify:* `uv run python -m tennis.ops paper-demo --help`.
  → `src/tennis/ops/` (`paper-demo` subcommand).
- [x] **T8-3** First live dry-run of the wrapper (or equivalent chain)
  against real APIs when `.env` has keys. Capture honest counts in
  `docs/tennis/m8_paper_demo_notes.md` — do not invent data.
  → 2026-07-27 UTC: today-only markets **0** (90 open markets exist
  but dated `26JUL26`); board/paper empty; also applied missing
  remote migration `create_tennis_predictions_edges_paper`.
- [x] **T8-4** If unmapped markets appear, CLI flag/output listing
  unmapped `yes_sub_title` for alias remediation (flag, don't guess
  aliases/player IDs).
  → `map-active --list-unmapped` + paper-demo default list; helpers in
  `src/tennis/markets/unmapped.py`.
- [x] **T8-5** `review` CLI under tennis signals: join persisted
  predictions → finished matches (+ optional fee-adjusted market mid
  from snapshots) → Brier / log loss (and vs market if mid available),
  filterable by day. Unit tests for scoring logic.
  → `python -m tennis.signals review`; `src/tennis/signals/review.py`;
  `tests/tennis/test_review_scoring.py`.
- [x] **T8-6** Paper-demo `--all-open` opt-in + live Jul 27 demo:
  wire flag through slate/map/snapshot/board/paper (do **not** change
  execute today-only default); print `open_total` / `today_filtered`;
  fix Kalshi date token parse to **YYMMMDD** (`26JUL27` = 2026-07-27);
  treat identical yes/no subtitles as one-sided; board scores
  upcoming/live as well as scheduled. Live dry-run 2026-07-27:
  today_filtered **66**, mapped **38**, board_rows **61**, BUY **5**;
  CSV `data/boards/tennis_board_2026-07-27.csv`. Notes updated in
  `docs/tennis/m8_paper_demo_notes.md`.

## T-M9 — Live odds display

Display-only live board of favorable Kalshi tennis odds. Reuse T-M6
board / T-M8 paper-demo assembly — **do not fork** edge math or
`EntryPolicy`. **Do not** enable `tennis_live_orders`. Multi-model
display ≠ Stage 2 trading (T-M7.5 stays NO-GO).

- [x] **T9-1** Record UI tech decision in `docs/tennis/m9_ui_decision.md`
  (default **Streamlit** per `TENNIS_PLAN.md` T-M9; note FastAPI+HTML
  override if owner rejects). Point `TENNIS_PLAN.md` / this file /
  `agents/tennis_agent.md` at the live display path. *Verify:* decision
  dated; exit criteria remain display-only; live flag stays false.
- [x] **T9-2** Extract a shared **board assembly** read path used by CLI
  and display: today slate → mapped markets → latest snapshots →
  `TennisBoardRow` fields (`match_id`, players, `kickoff_at`,
  `contract_outcome`, `market_ticker`, `model_probability`, break-even,
  `edge`, `conservative_edge`, `decision`, `reason`) plus
  `tennis_matches.status` / `set_scores` and freshness timestamps.
  Reuse `compute_board_edge` / `EntryPolicy` — no duplicated BUY math.
  *Verify:* unit tests that assembly output matches board CLI for a
  fixture slate; CLI still works.
  → Prefer something like `src/tennis/signals/board_data.py` (name
  flexible) called from `signals` board and the display app.
- [x] **T9-3** **Model registry** keyed by `model_version` for
  `BinaryMatchModel` implementations already in-repo (career Elo,
  surface, welo, logistic, rank baseline, market-implied, constant).
  Unhardcode `CareerEloModel` from board scoring; default remains
  `tennis-elo-career-v1`. *Verify:* registry resolves ≥2 versions;
  unknown version fails clearly; board CLI accepts `--model-version`.
  → `src/tennis/models/registry.py` (or equivalent).
- [x] **T9-4** Live **refresh** loop for the display process: re-pull
  Kalshi snapshots for open mapped tickers + refresh
  `status`/`set_scores` for the today slate on a documented cadence
  (~15–30s); re-run board assembly for the selected model(s). Surface
  as-of timestamps (scores, quotes, board). *Verify:* fixture/integration
  test or smoke that stale timestamps update; no secrets in client.
  → May call existing slate/map/snapshot helpers; keep service-role
  reads only (no browser→Supabase).
- [x] **T9-5** Streamlit (or chosen) **UX**: favorable **BUY** rows
  primary (sorted/filtered first); PASS secondary; each row shows model
  P vs fee-adjusted break-even / edge / conservative_edge / reason;
  players, kickoff, status, set_scores; no fake match clock; no order
  buttons. *Verify:* documented launch command; owner can read BUY vs
  PASS without CLI.
  → `uv run python -m tennis.display` → `:8010`; package under
  `src/tennis/display/`. **Card-first polish (2026-07-27):** single
  primary model on the face; Live / Upcoming sections; search / sort /
  live filter; PASS collapsed — see Follow-ups.
- [x] **T9-6** **Post-kickoff / live edge policy** per plan: pre-kickoff
  full BUY/PASS; in-play show model P + live mid + scores but do **not**
  silently treat live mid vs pre-match model as a fresh Stage 1 BUY
  (freeze last pre-kickoff decision and/or label `WATCH` /
  informational); finished/retired suppress BUY. *Verify:* unit tests
  for scheduled vs in-play vs finished fixtures; UI badges match policy.
  → Document exact rule in `docs/tennis/m9_live_edge_policy.md`.
- [x] **T9-7** Multi-model UI: selector and/or side-by-side for two
  `model_version`s without rewriting edge math or layout. *Verify:*
  switching models changes probabilities/decisions only; adding a
  third registered model needs registry entry + selector option only
  (extensibility acceptance — no display rewrite).
  → Demoted to sidebar **Research** expander (2026-07-27); primary face
  stays `tennis-elo-career-v1` until bake-off review.
- [x] **T9-8** Ops smoke + docs: one-command launch; today-UTC path
  (optionally chain after paper-demo refresh); capture honest notes in
  `docs/tennis/m9_display_smoke.md` (counts, refresh, policy). Assert
  `tennis_live_orders` remains false and no execute UI. *Verify:*
  smoke checklist runnable; docs committed with redacted/no secrets.

## Follow-ups (post–T-M9; not a new milestone)

### Landed 2026-07-27 (record)

- [x] **Bake-off snapshot 2026-07-27** — all registered models persisted via
  `tennis.signals board --persist`. Counts ≈ **47** preds each for
  constant / elo-career / elo-surface / logistic / welo; market-implied
  **6**; rank-baseline initially **0** then **20** after the rankings PIT
  fix. Artifacts (gitignored `data/boards/`):
  `tennis_board_2026-07-27_*.csv`,
  `tennis_board_2026-07-27_ALL_MODELS.csv`,
  `bakeoff_2026-07-27_*.json*`. Logistic bake-off is **logistic minus
  rankings** (ranking coefficient was 0 historically). Most matches were
  unfinished at snapshot time — scoring deferred (see Next).
  **Verification + tomorrow runbook:** `docs/tennis/bakeoff_2026-07-27.md`.
- [x] **Rankings PIT fix** — switched from `as_of_date < match_date` to
  capture-instant (`updated_at` → `RankingRecord.captured_at`) vs kickoff
  via `ranking_known_before` (`src/tennis/features/builder.py`; consumers
  in `models/rank.py`, `features/repository.py`). Provider has no
  publication date; **path B** chosen intentionally. Daily rankings cron
  still required for backtestability.
- [x] **T-M9 UI polish (card-first board)** — Streamlit redesigned: single
  primary model (`tennis-elo-career-v1`) on the face; model compare demoted
  to sidebar Research expander; match cards with two-sided probs, Kalshi
  BE, edge, pick / No trade; Live then Upcoming; search / sort / live
  filter; PASS collapsed. Green tracks the *pick* (tradeable side), not
  always the model favorite. Launch: `uv run python -m tennis.display` →
  `:8010`. Edge / `EntryPolicy` math untouched; display still
  `persist=False`. Live orders stay OFF.
- **Product direction (owner):** focus on **one** model done extremely
  well for profitability; multi-model is bake-off / research only. UI
  inspired by sports-ai.dev (card grid, not a multi-model dashboard).

### Next (unchecked) — post T-M9 workstream

Runbook for tomorrow's scoring: `docs/tennis/bakeoff_2026-07-27.md`.

1. [ ] **T9-F1 — Score bake-off day 2026-07-27** — after the slate
   finishes, run `uv run python -m tennis.signals review --day 2026-07-27`
   per model (`--model-version …`). Pick primary by **Brier / log loss +
   edge vs Kalshi mid**, not raw accuracy. Record winner in
   `docs/tennis/bakeoff_2026-07-27.md` (or a dated follow-up note).
   Default remains `tennis-elo-career-v1` until review says otherwise.
   *Status 2026-07-27 evening:* **partial — 91 / 268 scored** after day
   backfill; re-run as more matches finish (~177 unscored; market mid
   sparse). **Do not mark F1 done** until a fuller slate is scored.
   Board results strip + Refresh results support comparing finished
   matches while F1 stays open.
2. [x] **T9-F2 — Keep board face switchable (current)** — Research selector
   may change the displayed model; **do not lock** until bake-off completes.
   Verified on `cursor/t-m9-live-odds-display` (`display/app.py` sidebar).
3. [ ] **T9-F3 — Lock face to primary (after bake-off)** — **blocked** until
   T9-F1 picks a winner: default Streamlit face to primary; Research =
   compare-only. Owner sign-off before implementing.
4. [x] **T9-F4 — Explicit `captured_at` on `tennis_rankings`** — Supabase
   migration + ingestion write + prefer over `updated_at` in PIT
   (`ranking_known_before`). Path B (`updated_at` as capture instant)
   remains as fallback for pre-migration rows. **Landed**
   `cursor/t9-f4-f7-f9-followups`; **remote migration applied** 2026-07-27
   (`add_tennis_rankings_captured_at`; backfill verified).
5. [x] **T9-F5 — Daily rankings ingestion cron** — morning job before first
   kickoff (PIT backtestability after capture-instant fix). **Landed**
   `cursor/t9-f4-f7-f9-followups` — `uv run python -m tennis.ingestion rankings
   --allow-live`; runbook in `docs/tennis/m1_freshness_design.md`. **Ran once**
   2026-07-27 (`rankings_upserted=180`). Scheduler wiring (cron / GH Action)
   still manual.
6. [x] **T9-F6 — Widen ranking coverage / pagination** — more players in
   `tennis_rankings` so rank-baseline covers more of the Kalshi slate.
   **Landed** — default 12 pages (2400 rows/tour); override
   `LIVETENNIS_RANKINGS_MAX_PAGES`.
7. [x] **T9-F7 — Cache fitted models** — speed Streamlit reruns (~60s Elo
   fit on refresh). **Landed** `cursor/t9-f4-f7-f9-followups` — module-level
   cache in `board_data.py` keyed on train count + rankings digest.
8. [ ] **T9-F8 — Demote non-primary models to research-only** — **blocked**
   until after T9-F1; keep compare path; do **not** enable live orders.
9. [x] **T9-F9 — Toolbar filters** — `tournament_name` + `surface` on
   `TennisBoardRow` / cards. **Landed** `cursor/t9-f4-f7-f9-followups`.
10. [ ] **T9-F10 — Match-center expander** (later) — deeper per-match detail.
11. [x] **T9-F11 — Set-score predictions + blind test** — first non-binary
    tennis target: a best-of-3 scoreline distribution
    (`2-0 / 2-1 / 1-2 / 0-2`) with per-set win probability and expected
    total games. **Landed** `cursor/t9-f11-set-score-predictions`.
    - Model `tennis-setscore-elo-v1` (`src/tennis/models/set_score.py`):
      career-Elo `P` → per-set `s` via `P = s²(3 − 2s)` → scoreline split
      between straight sets and a decider using the empirical straight-set
      rate. Conditioning preserves the match-winner marginal exactly, so
      the set layer cannot degrade match-level calibration.
    - Blind test `uv run python -m tennis.backtest set-score --folds 5`
      (`src/tennis/backtest/set_score.py` + `cli.py`); reuses
      `harness.generate_folds`, so chronology logic is not forked.
      Multiclass log loss / Brier, exact-scoreline hit rate, per-set winner
      accuracy, games MAE, plus a match-winner summary.
    - Slate command `uv run python -m tennis.signals set-score --today
      YYYY-MM-DD`; history is restricted to matches starting strictly
      before the target UTC day. Output is JSON / CSV under gitignored
      `data/boards/` — **no Supabase write, no migration** (the multiclass
      run does not fit `tennis_backtest_runs`).
    - `best_of` is now loaded into `TennisMatchRecord` (it was written by
      ingestion but never read back), so best-of-5 is skipped explicitly
      instead of being scored in the wrong scoreline space.
    - **Result 2026-07-28 — the baseline loses to a trivial benchmark.**
      Walk-forward, 5 folds, 3 699 finished matches (2 972 with a usable
      best-of-3 scoreline), scored against a prior-frequency baseline on
      *identical* folds:

      | model | n | mc log loss | mc Brier | exact hit | games MAE | match Brier |
      | --- | --- | --- | --- | --- | --- | --- |
      | prior-frequency baseline | 2 426 | **1.199** | **0.653** | **0.490** | 4.85 | **0.239** |
      | `tennis-setscore-elo-v1` (gate 0/0) | 2 426 | 1.213 | 0.666 | 0.452 | **4.42** | 0.248 |
      | `tennis-setscore-elo-v1` (gate 2/4) | 455 | 1.257 | 0.684 | 0.446 | 4.61 | 0.247 |
      | `tennis-setscore-elo-v1` (gate 5/10) | 43 | 1.517 | 0.791 | 0.302 | 5.86 | 0.245 |

      It wins only on expected-games MAE. **Root cause is the data regime,
      not the parameterization:** 3 041 distinct players across 3 699
      finished matches, only 417 with ≥5 matches in the whole window, so
      per-player Elo has almost nothing to learn — every 2026-07-28
      prediction lands within 0.15 of a coin flip. There is also a strong
      `player_a`-slot bias (A wins ~60% of eligible matches) that the
      frequency baseline exploits for free and a per-player model does not.
      **Do not treat set-score output as a signal.**
    - Sufficiency defaults (≥5 prior clean matches **and** ≥10 prior sets
      per player) score only 43 of 3 000+ eval matches and 2 of the 81
      matches on 2026-07-28, so `--min-prior-matches` / `--min-prior-sets`
      are exposed on both CLIs. Defaults stay conservative.
    - Data note: the observed straight-sets share is **79.9%**, well above
      the ~65–70% expected for best-of-3 tennis. Either LiveTennis is
      truncating `set_scores` on some three-set matches or the ITF-heavy
      coverage genuinely skews that way — worth confirming before anyone
      builds on set-count numbers.

### Task candidates surfaced by T9-F11 (not fixed inline)

- **Backfill dies on long runs.** `tennis.ingestion backfill --from
  2026-04-01 --to 2026-07-28 --allow-live` ran ~17 min then failed with
  `RemoteProtocolError: ConnectionTerminated last_stream_id:19999` — the
  Supabase HTTP/2 connection hits its max-stream count because every row is
  a separate request. Partial writes landed (finished matches 2 595 →
  3 699). Needs batched upserts and/or client recycling, plus resumability.
  Note the CLI is piped in runbooks, so the non-zero exit is easy to miss.
- **`player_a`-slot bias.** Player A wins ~60% of eligible matches, so slot
  order carries information no per-player model uses. Either normalize slot
  assignment at ingest or add an explicit slot feature — and re-check
  whether existing match-winner metrics are partly measuring this.
- **Straight-sets share looks too high (79.9%).** Confirm whether
  LiveTennis truncates `set_scores` on three-set matches before trusting
  any set-count model.
- **Full-suite `uv run pytest` cannot collect** (pre-existing): duplicate
  test module basenames across `tests/ingestion`, `tests/signals`, and
  `tests/tennis` collide without package `__init__.py` files. Per-directory
  runs work. `tests/signals/test_predict_and_board.py::
  test_cli_board_mapped_quote_buy_and_pass` also fails on `main` (MLS).

## Open / blocked

- **`LIVETENNIS_API_KEY` required** — owner adds Basic-plan key to
  `.env` (never commit). API-Tennis abandoned after `cod=1004`. Blocks
  live T1-4 re-validation and full T-M1 exit (spot-check vs public
  source). Notes: `docs/tennis/m1_livetennisapi_notes.md`,
  `docs/tennis/m1_backfill_validation.md`. Documented history starts
  2026 season — pre-2026 depth is an endpoint/plan gap.
- T-M1 branch base: `cursor/t1-tennis-data-supabase` is rooted on
  `cursor/m7-3-4-5-risk-live-ops` (MLS tip with `supabase/migrations/`),
  then tennis docs + T0/T1 work — tennis tip alone lacked migrations.
- MLS `PLAN.md` / `TASKS.md` remain source of truth for soccer; tennis
  docs must not be merged into them.
- Optional `AGENTS.md` pointer to tennis docs requires owner sign-off.
