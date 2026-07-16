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
  abstracted behind an interface so the TBD vendor is swappable.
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
- **Soccer history API: provider is TBD.** M1 opens with a short,
  time-boxed decision spike (coverage, cost, rate limits, license) before any
  bulk ingestion. The ingestion interface keeps the swap cheap if the first
  choice disappoints.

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

### M0 — Bootstrap *(current)*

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

- Time-boxed provider spike: evaluate candidate soccer history APIs on MLS
  coverage depth, data quality, cost, rate limits, license; record the
  decision in `PLAN.md`, `AGENTS.md`, and `.env.example`.
- Supabase migrations for `teams` and `matches`; idempotent historical
  ingestion (upsert on provider external id) for several MLS seasons; sketch
  of a freshness job for keeping results current (implementation can slip to
  M2 if needed).
- **Exit criteria:** N seasons of MLS matches in Supabase; re-running
  ingestion produces zero duplicates; row counts and spot checks validated
  against a public source.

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

### M5 — Edge & signals

- Compare model probabilities vs. market-implied probabilities on the
  backtest and on live snapshots; quantify edge after fees.
- Calibrated entry signals (edge threshold with uncertainty) and exit signals
  (protect profit / cut when edge evaporates). Paper-trade ledger and metrics
  — hypothetical P&L, hit rate, calibration of traded edges. **No live
  execution.**
- **Exit criteria:** a paper-trade report over a meaningful window showing
  whether positive expected edge survives fees and realistic fills; a written
  go/no-go recommendation for M6.

### M6 — Execution *(later/optional — gated on M5)*

- Order placement through Kalshi, position/risk limits, kill switches.
- **Explicitly gated on M5 paper-trade results and owner sign-off.** Bankroll
  and risk policy are product decisions that belong in `SPEC.md` first.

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
  order execution before M6 is unlocked.

**Open questions**

- Soccer history API provider (M1 decision gate — do not bulk-ingest before
  it is settled and recorded).
- Kalshi MLS market structure: which contract types exist (moneyline-style
  team-to-win, draw markets, totals), and whether draws are separately
  traded — determines the exact 1X2 → contract mapping. Discovery in M4.
- `.env.example` key-name typo (`supbase_pubishable_key`) and overall naming
  convention — settle as part of the M0 settings contract.
- Bankroll sizing and risk policy — deferred, owner decision, `SPEC.md`.

## 8. Relationship to other documents

This plan operationalizes `AGENTS.md`; where they conflict, `AGENTS.md` wins
and this file should be corrected. `TASKS.md` holds the per-milestone work
items and is the source of truth for what to pick up next. `SPEC.md` is
owner-owned and not yet written — this plan makes no claims about product
requirements beyond what `AGENTS.md` states.
