# PLAN.md — Mikes Picks

> Architecture and milestones for the MLS prediction system, derived from the
> principles in `AGENTS.md` and `agents/sports-ml-specialist.md`.
> `SPEC.md` (product requirements) is owner-owned and **does not exist yet** —
> nothing in this plan should be read as a product spec. Where a decision
> depends on product requirements, it is listed under Open Questions.

## 1. Purpose

Predict pre-game MLS soccer match outcomes well enough — and with honest
enough uncertainty — to find profitable entry points in Kalshi prediction
markets, and to signal when to exit a position to protect profits. The bar is
not "beat a coin flip"; it is *beat the Kalshi market-implied probability*
after fees, on a chronologically honest backtest.

## 2. Prediction problem framing

Stated up front, per `AGENTS.md` (these are settled decisions, not open
questions):

1. **Prediction target.** Pre-game MLS match outcome probabilities. Primary
   output is **1X2** (home win / draw / away win) as a full probability
   vector. Kalshi contracts are binary (e.g. "Team X to win"), so model 1X2
   mass is mapped onto contracts by summing the relevant outcomes
   (e.g. P(not Team X win) = P(draw) + P(opponent win)). Totals/spreads are
   secondary and only pursued if Kalshi MLS market structure warrants it.
2. **Data regime.** Structured historical match results (scores, teams, date,
   venue) stored in Supabase. Modest volume — MLS seasons, hundreds of
   matches per year, not tracking/spatial data. Features are tabular plus
   slowly evolving team-strength state (ratings updated after each match).
3. **Decision use case.** Outputs feed real-money Kalshi trading decisions.
   **Calibration and edge vs. market matter more than raw accuracy.** Model
   outputs are entry/exit *signals* — calibrated probabilities with
   uncertainty — never order commands. Downstream trading logic owns
   thresholds and sizing.

### Model ladder (simple → richer)

Each rung must be backtested and beaten before moving to the next. Rationale:
soccer outcomes are score-driven, draws carry real probability mass, and MLS
sample sizes are small — so interpretable, generative models come before
black-box classifiers.

- **Evaluation floor — market + naive frequencies.** The Kalshi market-implied
  probability itself is the sanity floor; naive home/draw/away base rates are
  the second baseline. Any model that can't beat these on log loss is noise.
  (Named "evaluation floor" so it is not confused with milestone **M0 —
  Bootstrap**.)
- **Strength model — Elo (or Glicko)** team ratings with a home-advantage
  term. Interpretable, updates match-by-match, behaves sensibly with small
  samples and roster turnover.
- **Generative baseline — independent Poisson / Dixon–Coles-style goal
  model.** Model home/away goal rates from attack/defense strengths, derive
  1X2 from the scoreline distribution. This is the first *serious* model,
  preferred over classifiers because it handles draws natively and its
  parameters are inspectable.
- **Challenger — gradient boosting (LightGBM/XGBoost)** on leakage-safe
  pre-game features, either predicting 1X2 directly or residualizing against
  the Poisson/Elo outputs. Only after the generative baseline is backtested.
- **Explicitly deferred:** deep learning and live in-game models. Neither is
  justified until pre-game edge is proven on the walk-forward backtest.

When two rungs perform comparably, the simpler one wins.

## 3. System architecture

Three decoupled layers, per `AGENTS.md`: ingestion, features/models, and
markets/signals. Supabase is the system of record — models read features
from it, never from ad-hoc API calls at prediction time.

```
soccer history API ──▶ src/ingestion/ ──▶ Supabase (matches, teams)
                                              │
                                              ▼
                          src/features/ ──▶ Supabase (features, ratings state)
                                              │
                                              ▼
                          src/models/  ──▶ predictions (calibrated 1X2 + uncertainty)
                                              │
Kalshi API ──▶ src/markets/ (prices, ──────▶  ▼
               market↔match mapping)      src/signals/ ──▶ entry/exit signals
                                              │
                          src/backtest/ ◀─────┘  (walk-forward harness spans all of it)
```

### Folder layout (created as milestones need them, not up front)

- `src/ingestion/` — soccer history API → Supabase; idempotent, provider
  abstracted behind an interface (Bzzoiro Sports Data is the first implementation)
  so the vendor stays swappable.
- `src/features/` — leakage-safe pre-game feature builds reading Supabase.
- `src/models/` — Elo, Poisson/Dixon–Coles, GBDT challenger, calibration.
- `src/markets/` — Kalshi client (auth, market discovery, prices, order
  books) and market↔match mapping.
- `src/signals/` — entry/exit signal logic; consumes model probabilities and
  market prices, emits thresholded signals with uncertainty.
- `src/backtest/` — walk-forward evaluation harness.
- `tests/` — mirrors `src/` layout.
- `data/raw/`, `data/cache/` — already gitignored; scratch space only, never
  the system of record.

### Language & tooling (settled decisions)

- **Python 3.11+**, packaged with **`pyproject.toml` managed by `uv`** (one
  tool for venvs, locking, and installs; do not mix in pip-tools/poetry).
- **Core libraries** (proposed here, installed when milestones need them —
  not ad hoc): `pandas`, `numpy`, `scikit-learn`, `scipy`; `lightgbm` later
  at the challenger rung; `httpx` for API clients; `supabase` (supabase-py)
  for DB access; `pydantic` (+ `pydantic-settings`) for typed settings loaded
  from `.env`; `pytest` for tests.
- **Supabase schema** is managed via Supabase CLI migrations starting in M1
  — no hand-edited tables.
- **Kalshi** access via a thin client wrapper; auth is API key + RSA private
  key, both read from `.env` and never logged.
- **Soccer history API: Bzzoiro Sports Data (BSD) — settled after M1 provider switch.** MLS is
  `league_id=18`; auth is a single key in `.env` as `soccer_api_key` (header
  `Authorization: Token …`). Decision detail lives in §3a below. The ingestion
  interface stays provider-abstracted (`src/ingestion/providers/base.py`) so a
  future swap remains cheap.

### 3a. Soccer history provider decision (M1-1, revised)

**Winner: Bzzoiro Sports Data (BSD), MLS `league_id=18`.**
**Previous candidate / runner-up: API-Football (API-Sports).** Also considered earlier: football-data.org, TheSportsDB.

| Criterion | Bzzoiro Sports Data (BSD) | API-Football (API-Sports) | football-data.org |
| --- | --- | --- | --- |
| MLS depth | MLS `league_id=18`; season *metadata* back to ~2008, but **event rows currently only for 2025–2026** (verified 2026-07-17) | MLS `league_id=253` with deep historical fixtures | MLS not in free tier |
| Required fields | Stable event & team IDs, home/away names + IDs, UTC `event_date`, season year via `/seasons/`, status enum, scores; venue name often only on detail (list has `venue_id`) | Full fixture/team/venue/status set | Similar where covered |
| Auth / base URL | `Authorization: Token <key>`; `https://sports.bzzoiro.com`; list via `/api/v2/events/` | `x-apisports-key`; `v3.football.api-sports.io` | Paid for MLS |
| Cost / rate limits | Free football API; docs claim no hard daily quota (still handle 429 with backoff) | Free tier ~100 req/day | Paid for MLS |

**Why Bzzoiro wins (owner decision):** chosen as the system’s soccer history source; free football access, Token auth, offset/limit pagination, and stable external IDs for idempotent upserts. API-Football remains the documented previous candidate (deeper historical MLS fixtures on paper, but free-tier rate limits and the owner elected to switch).

**Season range (revised for M6): default backfill is 2025–2026.** The original M1-1 target was N=7 (2019–2025) for walk-forward depth. Against live Bzzoiro data, `/api/v2/events/?league_id=18&season_id=…` returns **0 events for 2019–2024**, ~540 finished events for 2025, and 2026 fixtures (including scheduled/upcoming). Encoded as `DEFAULT_BACKFILL_SEASONS = [2025, 2026]` in `src/ingestion/pipeline.py`. Expand further when older seasons gain event rows.

### 3b. Freshness job design (M1-5 — design settled, implementation may defer to M2)

Keeps recent results current after the historical backfill.

- **Cadence.** Daily at ~09:00 UTC (after the last West Coast kickoffs
  finish), plus optionally a second run ~06:00 UTC during the season.
  Match-day minute-level freshness is *not* a goal — pre-game modeling needs
  results, not live scores.
- **Scheduler.** External scheduled invocation of the **same Python
  ingestion path** the backfill CLI uses (`python -m ingestion.cli backfill
  --seasons <current>`): a cron/scheduled runner (GitHub Actions cron,
  a small VM cron, or any job runner) with `.env` provided via the runner's
  secret store. **Do not** re-implement fetch/normalize/upsert logic inside a
  Supabase Edge Function — duplicating the pipeline in Deno/TS invites drift;
  Supabase stays the system of record, not the compute host for ingestion.
- **Overlap / re-fetch window.** Each run re-fetches the **current season in
  full** (a season is one paginated request set, well within rate limits).
  That naturally re-covers postponements rescheduled weeks later, late score
  corrections, and status transitions (NS → FT, PST → rescheduled). No
  incremental cursor to get wrong.
- **Idempotent re-fetch.** Upserts keyed on `(source_provider, external_id)`
  — re-runs update `status`/`scores`/`kickoff_at` in place; append-only
  writes are forbidden for match data. A re-run with no upstream changes
  produces zero new rows.
- **Retries.** In-process: the provider client already retries 429/5xx/
  timeouts with exponential backoff honoring `Retry-After`. Job-level: one
  scheduled retry ~1h later on nonzero exit; after that, alert rather than
  hammer the API.
- **Observability.** Each run logs an `IngestSummary` (fixtures fetched,
  matches upserted, ambiguous-team skips) as its final line; the scheduler
  records exit status. Alert on: nonzero exit, `skipped_ambiguous_teams > 0`,
  or zero fixtures fetched in-season (likely provider/auth breakage).
  Secrets never appear in logs (enforced by settings redaction + tests).
- **Secret handling.** `soccer_api_key` and `supabase_secret_key` come from
  the scheduler's secret store into env vars at runtime; nothing on disk in
  the repo, nothing in logs.

## 4. Data model sketch (logical, not DDL)

High-level entities; concrete SQL DDL is an M1 deliverable via migrations.

- **teams** — canonical MLS team registry; id, names/aliases (for matching
  provider and Kalshi naming), conference.
- **matches** — one row per fixture: teams, kickoff datetime (UTC), venue,
  season, status, final score. Source provider + external id for idempotent
  upserts.
- **market_snapshots** — point-in-time Kalshi market state: market id/ticker,
  linked match, timestamp, yes/no prices, volume, order book summary. Never
  overwritten — snapshots are the record of what the market said when.
- **features** — versioned pre-game feature rows keyed by (match, feature-set
  version, computed-at). Only information knowable strictly before kickoff.
- **ratings_state** — team-strength state over time (Elo/attack/defense
  parameters), keyed by (team, as-of date, model version).
- **predictions** — model output per (match, model version, predicted-at):
  1X2 probability vector, uncertainty, and the feature-set version used.
- **backtest_runs** — run metadata: model + feature versions, walk-forward
  window config, metrics (Brier, log loss, edge vs. market), created-at.
  Every reported number must be reproducible from a run row.

## 5. Milestones

Ordered; each has explicit exit criteria. Work items live in `TASKS.md`.

### M0 — Bootstrap *(complete)*

Repo becomes a real Python project. Git is already initialized.

- `pyproject.toml` (uv), `src/` package skeleton with the folders above as
  empty packages, typed settings loading from `.env` via pydantic, basic
  logging config, pytest wired with a smoke test.
- Document and fix the `.env` key-naming contract — `.env.example` currently
  contains the typo `supbase_pubishable_key` and the naming convention needs
  to be settled before code reads these keys.
- **Exit criteria:** `uv sync` succeeds; `pytest` passes; settings object
  loads from `.env` without exposing secrets in repr/logs; `.env.example`
  matches the settings contract exactly.

### M1 — Soccer data → Supabase

- ~~Time-boxed provider spike~~ **done / revised** — Bzzoiro Sports Data (BSD)
  is the current winner (MLS `league_id=18`); API-Football was the previous
  candidate. Recorded in §3a, `AGENTS.md`, and `.env.example` (`soccer_api_key`).
  Available MLS event history currently starts at 2025 (not 2019–2025).
- Supabase migrations for `teams` and `matches`; idempotent historical
  ingestion (upsert on provider external id) for available MLS seasons
  (currently 2025; expand when provider fills older years); freshness
  job design in §3b (implementation may slip to M2).
- **Exit criteria:** 7 seasons of MLS matches in Supabase; re-running
  ingestion produces zero duplicates; row counts and spot checks validated
  against a public source (validation record:
  `docs/m1_backfill_validation.md`).

### M2 — Features

- Leakage-safe pre-game feature builds: rest days, recent form windows,
  home/away splits, head-to-head, season phase. Every feature documented with
  its "knowable before kickoff" justification.
- Team-strength state tables (`ratings_state`) populated chronologically.
- **Exit criteria:** features materialized in Supabase for all ingested
  matches; an automated leakage check (feature timestamps strictly before
  kickoff) passes; feature builds are deterministic and versioned.

### M3 — Baseline models + backtest harness

- Walk-forward (rolling-origin) backtest harness across multiple seasons —
  built *first*, since it defines what "good" means.
- Elo with home advantage; independent Poisson / Dixon–Coles goal model →
  1X2. Calibration layer (e.g. isotonic/Platt) evaluated on held-forward data.
- **Exit criteria:** Brier score, log loss, and reliability diagrams reported
  per season for both models vs. naive baselines; results reproducible from a
  `backtest_runs` row; no shuffled splits anywhere.

### M4 — Kalshi market layer

- Kalshi client: RSA auth from `.env`, MLS market discovery, price/order-book
  snapshots persisted to `market_snapshots`.
- Market↔match mapping (ticker parsing + team alias resolution), with
  ambiguous mappings surfaced rather than guessed.
- **Exit criteria:** scheduled snapshotting runs for live MLS markets; every
  active MLS market maps to a `matches` row or is explicitly flagged
  unmapped; market-implied probabilities derivable from snapshots (including
  fee handling).

#### M4 discovery findings (2026-07-17)

Live enumeration via `python -m markets discover` (captured in
`docs/m4_market_discovery.json`, 279 open markets) shows these MLS series:

| Series | Role | Notes |
| --- | --- | --- |
| `KXMLSGAME` | Per-match 1X2 | **Exactly 3 markets per event:** home team, away team, and `…-TIE` (draw). Titles share "X vs Y Winner?"; the YES subtitle distinguishes the outcome (`Tie` / team short name). |
| `KXMLSTOTAL` | Totals | Multiple "over X.5 goals" ladders per event. |
| `KXMLSSPREAD` | Spreads | "Team wins by more than X.5 goals" ladders. |
| `KXMLSBTTS` | Both teams to score | One market per event (`…-BTTS`). |
| `KXMLSCUP` / `KXMLSEAST` / `KXMLSWEST` | Season-long | Cup / conference winners — not match-mappable. |
| `KXMLSJOIN` | Off-field | "Who will join MLS…" — classified `unknown`. |

**Draw-market open question — resolved:** draws *are* separately traded on
Kalshi. Every `KXMLSGAME` event lists a dedicated `…-TIE` contract alongside
the two team-win contracts, so full 1X2 market-implied vectors can be formed
without inventing a residual draw. Example tickers for one fixture:

- `KXMLSGAME-26JUL22SJORL-SJ` (San Jose)
- `KXMLSGAME-26JUL22SJORL-ORL` (Orlando)
- `KXMLSGAME-26JUL22SJORL-TIE` (draw)

Live snapshots store point-in-time quotes as `interval_minutes = 0` rows in
`market_snapshots` (zero-width period; see migration
`20260717203000_extend_market_snapshots_live.sql`). Kalshi currently returns
fixed-point dollar fields (`yes_bid_dollars`, `orderbook_fp`, …); the client
prefers those and still accepts legacy integer-cent shapes.

### M5 — Edge & signals *(complete — machinery)*

- Compare model probabilities vs. market-implied probabilities on the
  backtest and on live snapshots; quantify edge after fees.
- Calibrated entry signals (edge threshold with uncertainty) and exit signals
  (protect profit / cut when edge evaporates). Paper-trade ledger and metrics
  — hypothetical P&L, hit rate, calibration of traded edges. **No live
  execution.**
- **Exit criteria:** a paper-trade report over a meaningful window showing
  whether positive expected edge survives fees and realistic fills; a written
  recommendation artifact for later live-execution gating.
- **Status (2026-07-17):** code path landed (`src/signals/`, predictions /
  edge_observations / paper ledger migration, settings-driven policies).
  Written recommendation is provisional **no-go for live execution** until
  owner thresholds + meaningful mapped paper window exist — see
  `docs/m5_go_no_go_recommendation.md`. Conservative signal/paper defaults
  live in settings / `.env.example` (not product policy). Live execution is
  deferred to **M7** (not M6).

### M6 — MLS prediction visibility + buy indicator *(code-complete; ops pending — mapped 1X2)*

Runnable MLS **decision board** — not live trading. Closes the gap between
fitted models / paper machinery and a human-readable per-match view.

- Ingest MLS **2026** (including scheduled/upcoming) alongside finished 2025
  history; rebuild features; rematch `map-active` so live Kalshi 1X2 markets
  can map to `matches` rows.
- Fit calibrated 1X2 models on finished history only; score unfinished
  pre-kickoff matches; upsert into `predictions`.
- Human-readable board (`python -m signals board`): teams, kickoff, model
  probs, fee-adjusted market break-even, edge, **BUY/PASS** via existing
  `EntryPolicy` / `compute_board_edge` (indicator only — not an order
  command). Table prints to stderr by default; JSON summary on stdout
  (`--no-table` to suppress the table).
- Optional CSV under gitignored `data/`; smoke commands documented in
  `TASKS.md`.
- **Exit criteria:** owner can run documented commands and see a per-match
  board with calibrated model 1X2, market break-even, and clear BUY/PASS
  reasons for mapped upcoming fixtures. **No live Kalshi orders.**
  As of 2026-07-26 on `cursor/m6-prediction-board`: Supabase project
  `dbbwwdecpqqxuegeovpl` linked + migrations applied; full smoke pipeline
  runs (ingest → features → predict → board with 258 scored fixtures).
  **M6 exit not met yet** on the live mapped-board path — Kalshi
  `KXMLSGAME` has no open/unopened markets (mapped 1X2 = 0). Two unblock
  paths: (1) re-run `map-active` / board when game markets list, or
  (2) a **settled Kalshi snapshot archive** (M6.5) that feeds paper/report
  and can satisfy the M6→M7 “mapped evidence” gate if the owner accepts
  archive candles as sufficient (owner decision — see Open Questions).

### M7 — Execution *(later/optional — gated on research + paper evidence + owner sign-off)*

Live Kalshi order placement with risk limits and kill switches. **Research
and paper gates come first** (phases A–F below); order-placement code
(M7-2+) stays last and locked until gates clear (see `TASKS.md` M7).

#### Betting research & gates *(before any order placement)*

How betting is supposed to work, and what must be proven before live
money. Phases are ordered; later phases consume artifacts from earlier
ones. Work items: **M6.5-*** (archive unblock) and **M7-R*** (research)
in `TASKS.md`, then **M7-0…5** (execution last).

| Phase | What | Why |
| --- | --- | --- |
| **A** | Model-only chronological backtest (M3) | Quality gate for calibration / log loss vs naive + market when snapshots exist. Keep; does not prove trade P&L. |
| **B** | Pre-M7 settled Kalshi archive | Discover settled MLS (focus `KXMLSGAME`) → map → bulk candles → `market_snapshots` → settlement-aware paper report. Unblocks evidence **without waiting** for open KXMLSGAME inventory. |
| **C** | Entry-timing research | Sweep hours-to-kickoff vs always-enter-at-T / first-signal; feeds `SPEC.md` entry windows. |
| **D** | Market-family priority | **v1:** `KXMLSGAME` 1X2. **v1.5:** BTTS + main totals from the same Poisson goal matrix (map + edge). Spreads later. Skip season-long `CUP` / `EAST` / `WEST` / `JOIN` for match betting. |
| **E** | Exit / profit-protection | Evaluate protect-profit and edge-evaporated policies on the archive **before** live. |
| **F** | Existing M7 gates | Paper report + `SPEC.md` thresholds/bankroll + written owner go → then execute CLI (`live_orders` still default false). |

**Honest ceilings:** post-fee edge is usually narrow; anything that looks
dramatically better is a probable bug or leak first. Archived candlesticks
are a weaker fill proxy than a live book (spread/depth/slippage less
faithful) — paper results on candles are necessary but not sufficient
proof of live profitability. Confidence for BTTS / over-under is not
“feel”; it is the same calibration + market-benchmark + paper discipline
as 1X2, after those contracts are scored and mapped (phase D / M7-R2).

- Order placement through Kalshi (`live_orders` default **false**; dry-run
  mode); position/risk limits and kill switches enforced before every order.
- Live monitoring: fills vs expected price, realized edge vs modeled edge;
  append-only live ledger distinct from `paper_*`.
- **Gates (all required before implementation past a gate checklist):**
  M6 exit via mapped live board **or** owner-accepted settled archive
  (M6.5) with settlement-aware paper attached to
  `docs/m5_go_no_go_recommendation.md`; phases C–E research notes feeding
  `SPEC.md` (entry timing, market families, exit policy); owner thresholds
  + bankroll/risk policy in `SPEC.md`; written owner sign-off on the M5
  recommendation (status ≠ provisional no-go). **Do not invent live
  trading code until F clears.**
- **Exit criteria:** position limits + kill switch covered by tests;
  default path never places orders; ops runbook for enable/disable, key
  rotation, and kill procedure; first supervised live session completed
  before marking M7 done.

## 6. Evaluation standards (non-negotiable)

Mirrors `AGENTS.md` and `agents/sports-ml-specialist.md`:

- **Metrics:** Brier score, log loss, and reliability diagrams. Raw accuracy
  is reported only as a footnote.
- **Chronology:** walk-forward / rolling-origin splits across multiple
  seasons. Never shuffle games into a random train/test split.
- **Benchmark:** always against Kalshi market-implied probability (and
  closing price where available). Beating naive baselines is necessary, not
  sufficient.
- **Leakage:** pre-game predictions use only features knowable strictly
  before kickoff; suspicious features get flagged, not silently included.
- **Uncertainty:** predictions and signals carry uncertainty estimates;
  downstream thresholds consume them.
- **Honesty about the ceiling:** sports models land in a narrow band above
  the market. Small, consistent, post-fee edge is the realistic target;
  anything that looks dramatically better should be treated as a probable bug
  or leak first.

## 7. Risks, non-goals, open questions

**Risks**

- MLS sample sizes are small; overfitting a single season is the default
  failure mode. Multi-season walk-forward is the guard.
- Kalshi MLS markets may be thin — low liquidity can erase modeled edge via
  spread and slippage. M5 paper trading must model this.
- Non-stationarity: roster turnover, expansion teams, rule changes. Recent
  data gets upweighted; ratings decay handled in M2/M3.

**Non-goals (for now)**

- Live in-game prediction, deep learning, other leagues/sports, and any live
  order execution before M7 is unlocked.

**Open questions**

- ~~Soccer history API provider~~ — settled: Bzzoiro Sports Data (BSD),
  see §3a (API-Football retained as previous candidate).
- ~~Kalshi MLS market structure / draw markets~~ — settled in M4 discovery
  findings above: `KXMLSGAME` events trade home / away / `TIE` plus separate
  totals, spreads, and BTTS series.
- `.env.example` key-name typo (`supbase_pubishable_key`) and overall naming
  convention — settle as part of the M0 settings contract.
- Bankroll sizing and risk policy — deferred, owner decision, `SPEC.md`.
- **Entry / exit thresholds and timing windows** — owner writes into
  `SPEC.md` after M7-R1 / M7-R4 research (defaults in settings are not
  product policy).
- **v1 market families** — plan default is `KXMLSGAME` 1X2 only; owner
  confirms whether v1.5 BTTS + main totals ship with or after first live
  (M7-R3).
- **Does settled candle archive alone satisfy M6 exit for M7 gating?** —
  owner yes/no; live mapped board remains the stronger path when
  KXMLSGAME is open. *(Still open as of 2026-07-26: M6.5 machinery +
  thin archive paper attached to `docs/m5_go_no_go_recommendation.md`;
  do not treat that attachment as an automatic yes.)*

## 8. Relationship to other documents

This plan operationalizes `AGENTS.md`; where they conflict, `AGENTS.md` wins
and this file should be corrected. `TASKS.md` holds the per-milestone work
items and is the source of truth for what to pick up next. `SPEC.md` is
owner-owned and not yet written — this plan makes no claims about product
requirements beyond what `AGENTS.md` states.
