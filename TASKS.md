# TASKS.md — Mikes Picks

Work items per milestone, derived from `PLAN.md`. Work **top-down within the
current milestone**; check items off as they are completed. One task ≈ one
focused PR where practical. Reference task IDs in commits/PRs.

**Current milestone: M1 — Soccer data → Supabase.**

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

- [ ] **M2-1** Supabase migration for `features` and `ratings_state` tables
  (versioned, keyed per `PLAN.md` §4). *Verify:* migration applies cleanly.
- [ ] **M2-2** Leakage-safe pre-game feature builds in `src/features/`: rest
  days, recent-form windows, home/away splits, head-to-head, season phase.
  Each feature documented with its "knowable before kickoff" justification.
  *Verify:* unit tests on hand-computed fixtures.
- [ ] **M2-3** Automated leakage check: every feature value's as-of timestamp
  is strictly before match kickoff. *Verify:* check runs in the test suite
  and fails on a deliberately leaked fixture.
- [ ] **M2-4** Chronological team-strength state population (walk matches in
  kickoff order, persist `ratings_state`). *Verify:* re-running is
  deterministic; state at date D uses only matches before D.

## M3 — Baseline models + backtest harness

- [ ] **M3-1** Walk-forward backtest harness in `src/backtest/` (rolling
  origin across seasons, per-season metric reporting, `backtest_runs`
  persistence). Built before any model is tuned. *Verify:* harness test with
  a dummy constant-probability model reproduces naive base rates.
- [ ] **M3-2** Naive baselines: home/draw/away historical frequencies (and a
  market-implied baseline once M4 data exists). *Verify:* Brier/log loss
  reported via the harness.
- [ ] **M3-3** Elo model with home-advantage term in `src/models/`;
  hyperparameters (K, home bonus) chosen on walk-forward, not in-sample.
  *Verify:* beats naive baselines on log loss across seasons.
- [ ] **M3-4** Independent Poisson / Dixon–Coles goal model → 1X2
  distribution. *Verify:* backtested vs. Elo and baselines; reliability
  diagrams generated.
- [ ] **M3-5** Calibration layer (isotonic or Platt, chosen on held-forward
  data) applied to the best model. *Verify:* reliability improves without
  log-loss regression.
- [ ] **M3-6** Backtest report: Brier, log loss, reliability per season for
  all rungs; written honest assessment of the gap to market. *Verify:* every
  number traceable to a `backtest_runs` row.

## M4 — Kalshi market layer

- [ ] **M4-1** Kalshi client in `src/markets/`: RSA-signed auth from `.env`,
  request signing, rate-limit handling. *Verify:* authenticated smoke call
  succeeds; no key material in logs.
- [ ] **M4-2** MLS market discovery: enumerate contract types actually
  offered (team-to-win, draw, totals) and document the structure in `PLAN.md`
  (resolves the draw-market open question). *Verify:* discovery output
  reviewed against the live Kalshi UI.
- [ ] **M4-3** Supabase migration + snapshot writer for `market_snapshots`
  (prices, volume, order-book summary; append-only). *Verify:* scheduled
  snapshot run captures live MLS markets.
- [ ] **M4-4** Market↔match mapping via ticker parsing + team aliases;
  ambiguous mappings flagged, never guessed. *Verify:* every active MLS
  market maps to a `matches` row or is explicitly listed unmapped.
- [ ] **M4-5** Market-implied probability derivation from snapshots,
  including Kalshi fee handling. *Verify:* unit tests against hand-computed
  examples.

## M5 — Edge & signals

- [ ] **M5-1** Edge computation: model probability vs. market-implied
  probability (after fees) on backtest and live snapshots, stored per
  (match, market, timestamp). *Verify:* spot-checked against manual
  calculation.
- [ ] **M5-2** Entry signal: calibrated edge threshold with uncertainty in
  `src/signals/`; thresholds are parameters, not hard-coded. *Verify:*
  backtest of signal firing on historical snapshots.
- [ ] **M5-3** Exit signal: protect-profit / edge-evaporated logic with the
  same calibration discipline. *Verify:* backtest shows exits improve
  realized paper P&L vs. hold-to-settlement.
- [ ] **M5-4** Paper-trade ledger + metrics: hypothetical P&L with realistic
  fills and fees, hit rate, calibration of traded edges. **No live orders.**
  *Verify:* report over a meaningful live window.
- [ ] **M5-5** Written go/no-go recommendation for M6 based on paper results;
  requires owner sign-off.

## Backlog — M6 Execution *(gated on M5 + owner sign-off)*

- [ ] **M6-1** Bankroll and risk policy — owner product decision, belongs in
  `SPEC.md` before any implementation.
- [ ] **M6-2** Order placement through Kalshi with position limits and a kill
  switch.
- [ ] **M6-3** Live monitoring: fills vs. expected prices, realized edge vs.
  modeled edge.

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
- `SPEC.md` does not exist yet (owner-owned). Tasks that need product
  decisions (M5-5, M6-1) are blocked on it.
