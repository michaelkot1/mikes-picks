# TENNIS_PLAN.md — Mikes Picks Tennis Vertical

> Architecture and milestones for a **tennis** prediction vertical that is
> **parallel to but separate from** the MLS soccer stack documented in
> `PLAN.md` / `TASKS.md`. Work items live in `TENNIS_TASKS.md`. Agent
> overview: `agents/tennis_agent.md`.
>
> This file is **not** a product trading spec. Entry/exit thresholds and
> bankroll policy for tennis remain open until paper evidence exists —
> prefer omitting `TENNIS_SPEC.md` until then.

## 1. Purpose

Predict pre-match ATP/WTA singles winners well enough — and with honest
enough uncertainty — to find profitable entry points in Kalshi tennis
match markets, and later (research-gated) explore mid-match / set-loss
entry. The bar is not "beat a coin flip"; it is *beat the Kalshi
market-implied probability* after fees, on a chronologically honest
walk-forward backtest.

Tennis is a **separate vertical**: own tables, own ingestion package,
own models. Shared infrastructure is limited to Kalshi client patterns,
settings/logging, and (where appropriate) signal/risk/paper/live
mechanics — never soccer schemas or 1X2 Poisson models.

## 2. Prediction problem framing

Settled for Stage 1 (pre-match):

1. **Prediction target.** Binary match winner (player A vs player B).
   Tennis has **no draws**. Kalshi contracts are binary YES markets per
   player; model output is P(player wins) ∈ (0, 1).
2. **Data regime.** Structured historical match results (players, date,
   tournament, surface, set scores, retirement/walkover flags) plus
   rankings and H2H. Volume is larger than MLS (tour-level ATP/WTA),
   still tabular — not tracking/spatial. Features are tabular plus slowly
   evolving player-strength state (Elo / surface Elo / WElo).
3. **Decision use case.** Outputs feed real-money Kalshi trading
   decisions. **Calibration and edge vs. market matter more than raw
   accuracy.** Model outputs are entry/exit *signals* — never order
   commands. Downstream trading logic owns thresholds and sizing.

### Model ladder (simple → richer) — state up front

Each rung must be backtested and beaten (or at least not worse on
calibration + market edge) before moving to the next. Rationale: tennis
strength is player- and surface-specific; markets already embed most
public information (Wilkens ~70% accuracy ceiling); prefer interpretable
ratings before black-box classifiers.

- **Evaluation floor — rank baseline + Kalshi mid.** Official ranking
  (or ranking-points) logistic as the naive floor; Kalshi mid (fee-
  adjusted) as the market floor. Any model that cannot beat these on
  log loss / Brier is noise.
- **Career Elo (538-style).** Match-by-match Elo with K decaying in
  career matches played; Grand Slam upweight optional. Interpretable,
  strong literature baseline (Kovalchik 2016; FiveThirtyEight).
- **Surface Elo.** Separate or surface-weighted ratings (hard / clay /
  grass). Surface is first-class in tennis — prefer surface Elo before
  stacking exotic features.
- **WElo (Weighted Elo).** Scoreline-weighted Elo updates (Angelini et
  al. 2022) — how a win/loss was achieved, not only the binary result.
- **Challenger — calibrated logistic / LightGBM.** Leakage-safe
  pre-match features (Elo gaps, surface Elo, H2H, recent form, set-win
  rates, rest, ranking). Only after Elo/WElo are walk-forwarded.
  Calibration (isotonic/Platt) on held-forward data.
- **Stage 2 (later, gated) — set-loss / live mid-match entry.** Separate
  milestone (T-M7.5). Literature supports mid-match modeling conceptually,
  but there is **no proven set-loss ROI vs. live market** for this
  project yet — treat as research, not a production promise.
- **Explicitly deferred:** deep learning; scraping-heavy live pipelines;
  grand-slam futures and game/set props as primary targets (secondary
  after match-winner edge is proven).

When two rungs perform comparably, the simpler one wins.

**Honesty about the ceiling:** well-built models typically land near
~70% accuracy; beating bookmakers/Kalshi after fees is hard. Do not
overpromise (see §8 Evidence base).

## 3. System architecture

Three decoupled layers, same principles as MLS: ingestion →
features/models → markets/signals. Supabase remains the system of
record for tennis history — models read tennis-prefixed tables, never
ad-hoc API calls at prediction time.

```
LiveTennisAPI (primary) ──▶ src/tennis/ingestion/ ──▶ Supabase (tennis_*)
   Matchstat RapidAPI (fallback)                            │
                                                          ▼
                                      src/tennis/features/ ──▶ tennis features / Elo state
                                                          │
                                                          ▼
                                      src/tennis/models/  ──▶ P(win) + uncertainty
                                                          │
Kalshi API ──▶ src/markets/kalshi.py ──────────────────▶  ▼
               (reuse client/paginate/snapshots)   src/tennis/signals/ (or shared signals)
               tennis discovery/map wrappers                 │
                                      src/tennis/backtest/ ◀─┘
```

### What to reuse from the MLS stack

- `src/markets/kalshi.py` — `KalshiClient`, pagination, auth, snapshot
  patterns (same patterns as `discover_mls_*`, but **new** tennis
  discovery helpers — do not overload MLS discovery).
- Signal / risk / paper / live **patterns** (ledger shapes, dry-run
  execute, kill switches) — adapt behind tennis-specific CLIs or a
  clear `sport=` / package boundary so MLS and tennis bankrolls can
  stay separate if the owner chooses.
- Settings / logging / secrets redaction conventions.

### What NOT to reuse

- Soccer provider (`bzzoiro`) or any MLS ingestion path.
- 1X2 Poisson / Dixon–Coles / draw models.
- `discover_mls_*` as the tennis discovery path.
- Soccer `teams` / `matches` tables as shared rows for tennis fixtures.

### Intended folder layout (created as milestones need them)

- `src/tennis/ingestion/` — LiveTennisAPI → Supabase; provider-abstracted
  so Matchstat RapidAPI can be a fallback.
- `src/tennis/features/` — leakage-safe pre-match features + Elo state.
- `src/tennis/models/` — rank baseline, Elo, surface Elo, WElo,
  logistic/LightGBM challenger, calibration.
- `src/tennis/markets/` — thin wrappers: tennis series discovery,
  player↔market mapping (may call into `src/markets/kalshi.py`).
- `src/tennis/signals/` — edge vs Kalshi, paper ledger, board (optional).
- `src/tennis/display/` — live odds UI (T-M9; Streamlit default; read-only).
- `src/tennis/backtest/` — walk-forward harness for binary outcomes.
- `tests/tennis/` — mirrors the above.
- `docs/tennis/` — discovery spikes, validation notes, go/no-go artifacts.
- `data/raw/`, `data/cache/` — gitignored scratch only.

Exact package names may be refined in T-M0; the constraint is
**namespace separation** from soccer `src/ingestion/` / `src/models/`.

### Language & tooling

Same settled stack as the MLS plan where it already exists in-repo:
Python 3.11+, `uv` / `pyproject.toml`, `pandas` / `numpy` /
`scikit-learn` / `scipy`, `httpx`, `supabase`, `pydantic-settings`,
`pytest`; `lightgbm` only when the challenger rung needs it. Supabase
schema via CLI migrations. No ad-hoc dependencies without a task note.

### 3a. Tennis history provider decision (settled for planning)

| Role | Provider | Notes |
| --- | --- | --- |
| **Primary** | [LiveTennisAPI](https://livetennisapi.com) | REST + history (`/history/matches` on Basic+). Env: `LIVETENNIS_API_KEY`. Auth: Bearer / `X-API-Key`. |
| **Fallback** | Matchstat Tennis API (RapidAPI) | Use if LiveTennisAPI coverage/rate limits block a milestone. |
| **Deprecated** | API-Tennis | Abandoned after credential failure (`cod=1004`); see archived T0 notes. |
| **Research history only** | Jeff Sackmann CSVs | CC BY-NC-SA — **not for commercial / production trading** without a separate license. Offline research / method checks only. |
| **Last resort** | Scraping SofaScore / Flashscore | Owner approval required; not a default path. |

**T1-1 (2026-07-26, updated):** Primary switched to LiveTennisAPI — see
`docs/tennis/m1_provider_decision.md` and
`docs/tennis/m1_livetennisapi_notes.md`. Documented history depth starts
**2026 season** (late April 2026+). Live backfill stays gated until owner
adds `LIVETENNIS_API_KEY` and smoke passes.

**Injuries:** weak across APIs — prefer retirement / walkover flags on
results over speculative injury features.

**Weather:** optional later (e.g. OpenWeather by venue) for outdoor
matches only; not Stage 1.

**Freshness (T1-5):** design in `docs/tennis/m1_freshness_design.md` —
implementation deferred until live backfill unblocks.

### 3b. Kalshi tennis markets (verified for planning)

| Series | Role |
| --- | --- |
| `KXATPMATCH` | ATP match winner (primary) |
| `KXWTAMATCH` | WTA match winner (primary) |

- **Event pattern:** e.g. `KXATPMATCH-26JUL27GIRHEW` — date token +
  player abbreviation stem; **markets per player** under the event.
- **Player names:** prefer `yes_sub_title` (and related subtitle fields)
  for name matching — do not invent names from ticker crumbs alone.
- **Discovery:** `GET /markets?series_ticker=KXATPMATCH&status=open`
  (and WTA), paginate via existing client helpers, group by event,
  filter date token for “today” / target slate.
- **Settlement:** ATP/WTA rules; contract PDF `TENNISMATCH.pdf`
  (Kalshi) — confirm fee and settlement details before live sizing.
- **Deferred secondary:** grand-slam futures, game/set props — only
  after match-winner paper edge is proven.

Spike artifact target (T-M4 / early T0):
`docs/tennis/m4_market_discovery.json` (or equivalent).

## 4. Data model sketch (logical, not DDL)

Prefer **tennis-prefixed** tables so MLS and tennis never share rows:

- **tennis_players** — canonical player registry; tour (ATP/WTA),
  provider external ids.
- **tennis_player_aliases** — cross-source name matching (LiveTennisAPI ↔
  Kalshi `yes_sub_title` ↔ optional Sackmann research ids).
- **tennis_matches** — one row per singles fixture: players, scheduled
  start (UTC), tournament, surface, best-of, status, set scores,
  winner, retirement/walkover flags. Upsert on
  `(source_provider, external_id)`.
- **tennis_rankings** — point-in-time official rankings (as-of date).
- **tennis_ratings_state** — Elo / surface Elo / WElo state keyed by
  (player, as-of, model version).
- **tennis_features** — versioned pre-match feature rows
  (match, feature-set version, computed-at); knowable strictly before
  start.
- **tennis_market_snapshots** — or a sport-discriminated shared
  snapshots table if MLS already uses a generic shape; tennis mapping
  must still key to `tennis_matches`, never soccer `matches`.
- **tennis_predictions** / **tennis_backtest_runs** — binary P(win),
  metrics (Brier, log loss, edge vs Kalshi), reproducible run metadata.

Concrete DDL is a T-M1 deliverable via Supabase migrations.

## 5. Milestones

Ordered; each has exit criteria. Checkbox work items: `TENNIS_TASKS.md`
(IDs `T0-*` … `T9-*`, research `T7.5-*`). Aligns with scout **T-M\*** and
research **T0–T9** naming.

### T-M0 — Bootstrap

Settings key contract for tennis (`LIVETENNIS_API_KEY`, etc.), package
stubs under `src/tennis/`, LiveTennisAPI smoke test, Kalshi tennis
discovery spike skeleton. No bulk ingestion.

- **Exit criteria:** settings load tennis keys without leaking secrets;
  package imports; documented smoke commands for API trial + Kalshi
  series list (may be dry-run / fixture-backed until keys exist).

### T-M1 — Tennis data → Supabase

Migrations for `tennis_*` core tables; provider-abstracted ingestion;
historical backfill for Kalshi-relevant singles in scope; freshness design;
player alias design for Kalshi name match.

- **Exit criteria:** idempotent upserts; spot-checked scores vs a
  public source; alias strategy documented; Kalshi coverage scope
  decided by owner (ingest whatever match types Kalshi lists).

### T-M2 — Features

Leakage-safe pre-match features: surface, H2H, form windows, rest,
set-win rates, ranking gaps. Chronological Elo / surface Elo state.

- **Exit criteria:** features + ratings materialized; automated
  leakage check (as-of strictly before match start); deterministic
  rebuilds.

### T-M3 — Baseline models + walk-forward

Walk-forward harness for binary outcomes; rank baseline → career Elo →
surface Elo → WElo → calibrated logistic/LightGBM challenger.
Always report Brier / log loss / reliability **and** edge vs Kalshi mid
once market history exists (market baseline may stub until T-M4).

- **Exit criteria:** reproducible `tennis_backtest_runs`; no shuffled
  splits; honest comparison to market when snapshots available.

### T-M4 — Kalshi tennis discovery / map / snapshot

Discover open `KXATPMATCH` / `KXWTAMATCH` markets; persist discovery
JSON; map markets → `tennis_matches` via aliases + `yes_sub_title`;
snapshot prices/books.

- **Exit criteria:** every open match market maps or is explicitly
  unmapped; fee-aware market-implied probs derivable from snapshots.

### T-M5 — Edge & paper signals

Compare model P(win) to Kalshi mid after fees; paper ledger; go/no-go
writeup. **No live orders.**

- **Exit criteria:** paper report over a meaningful window;
  recommendation artifact under `docs/tennis/`.

### T-M6 — Board / buy indicator *(optional mirror of MLS)*

Human-readable tennis board: players, start time, model P, market
break-even, BUY/PASS indicator only (not an order).

- **Exit criteria:** owner can run a documented CLI and see mapped
  upcoming matches with clear PASS/BUY reasons.

### T-M7 — Gated live execution

Reuse risk / kill-switch / dry-run patterns from the MLS execution
path. Tennis-specific enable flag stays false until paper gates + owner
sign-off. Decide shared vs separate bankroll (open question).

- **Exit criteria:** dry-run proven; live flag default off; ops notes
  for enable/disable and kill.

### T-M7.5 — Set-loss / live second stage *(research)*

Offline mid-match / set-loss modeling research. Literature supports
the *possibility* of mid-match models; **no proven ROI vs live Kalshi
for this project** until shown. Gate any live mid-match trading behind
separate evidence.

- **Exit criteria:** research note with metrics vs live/next-tick
  market; explicit go/no-go — default no-go until edge survives fees.

### T-M8 — Paper-live demo / measurement

Ops path to **show what the model predicts live on paper** (not real
money): today's Kalshi tennis markets → map → snapshot → Career Elo
board vs fee-adjusted mid → persist predictions → later review all
persisted predictions vs finished outcomes (Brier / log loss, vs
market when mid exists). CLI / JSON / CSV only — no dashboard.

Demo signal is **career Elo board vs Kalshi mid**; calibration vs
market matters more than raw accuracy. **`tennis_live_orders` stays
false.** Stage 2 set-loss stays parked (T-M7.5 NO-GO).

- **Exit criteria:** one-command today-UTC paper-demo wrapper; review
  scoring for all persisted predictions (not only accepted paper
  trades); dry-run notes with honest counts; unmapped `yes_sub_title`
  listing for alias remediation (flag, don't guess); live flag remains
  off.

### T-M9 — Live odds display

**Display-only** live view of favorable Kalshi tennis odds: today's
slate → mapped markets → model board rows (BUY/PASS) with live match
status and set scores, continuously refreshed. **No live orders.**
`tennis_live_orders` stays false. Stage 2 set-loss / mid-match *trading*
stays parked (T-M7.5 NO-GO); showing live scores next to a pre-match
edge is UI, not Stage 2 entry.

#### Architecture

Sits on top of T-M6 board math and T-M8 paper-demo assembly — **reuse,
do not fork** edge / `EntryPolicy` / fee-adjusted break-even:

```
Kalshi (today slate) ──▶ discover / map / snapshot ──┐
LiveTennisAPI (status, set_scores) ──▶ tennis_matches ┼──▶ board assembler
Model registry (BinaryMatchModel by model_version) ──┘         │
                                                               ▼
                              read API / service process ──▶ live display
                              (no browser → Supabase; RLS = service_role)
```

- **Read path:** a small server-side process (same Python stack) runs or
  calls the existing board/signal pipeline, assembles `TennisBoardRow`-
  shaped payloads (plus status / set_scores / freshness), and serves
  them to the UI. Prefer one assembly function shared with CLI board so
  CLI and display never disagree on BUY/PASS.
- **Refresh loop:** periodic re-fetch of (1) Kalshi snapshots for open
  mapped tickers, (2) `tennis_matches.status` + `set_scores` for the
  today slate, (3) board re-score for the selected `model_version`(s).
  Target cadence: ~15–30s for status/scores; snapshots on the same
  loop or a slightly slower sibling. Surface **as-of timestamps** (board
  computed-at, last snapshot `observed_at`, last score refresh) so
  staleness is visible.
- **Display-only:** no `execute`, no order buttons, no enable-flag UI.
  Paper-demo / review remain CLI ops paths.

#### UI tech default (decision note)

**Recommended default: Streamlit** under `src/tennis/display/` (or
`python -m tennis.display` on port **8010**). Rationale: stays on the Python stack the
owner already runs; one process can call board assembly + refresh;
tables / filters / model selector are cheap; continuous refresh is
straightforward (`st.fragment` / timed rerun / meta-refresh). Looks good enough for an
internal ops board without a frontend build. Decision:
`docs/tennis/m9_ui_decision.md`; smoke: `docs/tennis/m9_display_smoke.md`.

**Owner override:** FastAPI + simple server-rendered HTML (or HTMX) is
acceptable if Streamlit’s look/refresh model is rejected — same read
assembly and security rules. Record the choice in `docs/tennis/m9_*`
before implementation; do not invent a second parallel data path.

#### UX goals

- **Favorable first:** BUY rows (`conservative_edge >= signal_min_entry_edge`,
  default 0.03 with uncertainty margin 0.02) are the primary surface —
  sorted/filtered to the top. PASS is secondary (collapsible or
  separate section), never competing visually with BUY.
- **Model vs market clear:** show `model_probability`, fee-adjusted
  Kalshi break-even, `edge`, `conservative_edge`, and decision reason
  on every row. Contract outcome + `market_ticker` must be readable.
- **Match context:** players, scheduled `kickoff_at`, live
  `status`, and `set_scores` (jsonb — no match clock / point-by-point
  exists; do not fake a clock).
- **Freshness:** always show when quotes and scores were last updated;
  dim or badge stale rows when refresh lags.

#### Multi-model extension

Board today hardcodes `CareerEloModel`. T-M9 **unhardcodes** via a
small **model registry** keyed by existing `model_version` strings
(`tennis-elo-career-v1`, surface, welo, logistic, rank baseline,
market-implied, constant, …) implementing `BinaryMatchModel`.

- UI: **selector** (default career Elo) and/or **side-by-side** columns
  for 1–2 versions — same edge math, different `model_probability`.
- Adding a model = register + ensure predictions can be produced for
  the slate; **do not** rewrite break-even / `EntryPolicy` / display
  layout for each model.
- Multi-model **display** ≠ Stage 2 trading and ≠ flipping live orders.

#### Live / post-kickoff edge policy (honest)

Pre-match edge assumes quotes and model P are pre-kickoff. In-play
Kalshi mids and post-start scorelines **change the meaning** of edge.
T-M9 must not silently show a pre-match BUY as if it were a live
edge.

**Default policy (record in m9 docs; implement exactly):**

1. **Pre-kickoff** (`now < kickoff_at`, status scheduled/upcoming):
   full BUY/PASS from current board math (live snapshot vs model P).
2. **Post-kickoff / in-play:** still show model P (last fit), live
   book mid, and set scores — but label the trade signal as
   **pre-match** (e.g. freeze decision from last snapshot with
   `observed_at < kickoff_at`, or show live mid as **informational
   only** with decision = `WATCH` / no BUY). Never present a live mid
   vs pre-match model as a fresh Stage 1 entry without an explicit
   badge.
3. **Finished / retired:** show outcome context; suppress BUY.

No point-by-point model and no match clock in v1 — status + set_scores
only.

#### Security

- RLS remains **service_role only** — no direct browser → Supabase.
- Secrets stay in `.env` / server process; never embed Kalshi or
  Supabase keys in client bundles or Streamlit secrets committed to
  git.
- Display process uses the same settings/redaction conventions as
  other tennis CLIs.

#### Exit criteria

- Documented Streamlit (or owner-overridden) app launches with one
  command; reads today slate + board without forking edge math.
- Favorable (BUY) odds are the primary view; model P vs break-even /
  edge / reason are unambiguous.
- Live `status` + `set_scores` and Kalshi quotes refresh on a documented
  cadence; as-of timestamps visible; no fake match clock.
- Post-kickoff rows follow the honest edge policy (no silent wrong
  BUY).
- Model registry + UI selector (or side-by-side) works for at least
  **two** `model_version`s without rewriting display or `EntryPolicy`.
- `tennis_live_orders` remains false; no order UI.
- Smoke path + `docs/tennis/m9_*` notes committed (counts, refresh
  behavior, policy).

## 6. Evaluation standards

- Prefer Brier / log loss / reliability over raw accuracy.
- Always benchmark against Kalshi mid (fee-adjusted) when snapshots
  exist; ranking baselines alone are insufficient for a trade decision.
- Walk-forward / rolling-origin only — never shuffle matches into a
  random train/test split.
- Retirements / walkovers: define handling up front (exclude from
  rating updates vs. score as losses) and keep consistent in backtest
  and live.
- Report uncertainty alongside point probabilities where practical.

## 7. Open questions (owner)

1. **LiveTennisAPI Basic key** — owner adds `LIVETENNIS_API_KEY` and
   confirm rate limits / historical depth for Kalshi-relevant singles.
   *(Provider switched from API-Tennis after `cod=1004`; see
   `docs/tennis/m1_livetennisapi_notes.md`. Docs claim history from
   2026 season onward — pre-2026 backfill may need another source.)*
2. **Ingestion scope vs Challenger/ITF (T1-6)** — **Decided 2026-07-26
   (owner):** Tour-only vs Challenger “doesn't matter” as a product
   constraint. **Must be able to predict any tennis game on Kalshi
   today.** Ingestion therefore covers match types that appear on Kalshi
   tennis markets (`KXATPMATCH` / `KXWTAMATCH`, including qualification),
   not an artificial Tour-ATP/WTA-only filter that would drop
   Kalshi-listed events. Practical v1 filters: LiveTennisAPI `atp` /
   `wta` / `challenger` singles (mapped to `tour` ATP/WTA for schema).
   ITF/doubles stay out until discovery shows Kalshi markets for them.
   No scraping.
3. **Bankroll / risk** — shared MLS+tennis risk pool vs tennis-only
   limits and kill switches?
   - **Decision (provisional, 2026-07-27 — T7-1):** tennis-separate
     enable/risk until owner confirms. Implementation uses
     `tennis_live_orders` (default `false`), independent of MLS
     `live_orders`. Shared infra guards (`risk_kill_switch`,
     `risk_max_contracts`, `risk_max_notional_dollars`) are reused for
     the live path; concurrent-position / daily-loss remain open (same
     as MLS `submit_orders`). Owner still needs to confirm shared vs
     tennis-only **bankroll pool** before any live flip.
4. **AGENTS.md pointer** — optional one-line link to
   `TENNIS_PLAN.md` / `agents/tennis_agent.md` (requires owner
   sign-off to edit `AGENTS.md`).
5. **Sackmann** — confirm research-only use; no prod trading features
   derived solely from NC-SA data without license.

### Decisions (recorded)

| Date | Topic | Choice | Status |
| --- | --- | --- | --- |
| 2026-07-26 | Ingestion scope vs Challenger/ITF | Cover Kalshi-listed match types (incl. qualification / challenger singles as needed) | Owner decided |
| 2026-07-27 | Tennis live enable / bankroll | Tennis-separate `tennis_live_orders=false` default; do not share MLS `live_orders` flip | Provisional until owner confirms bankroll pool |

## 8. Evidence base

Short list of sources that shape the model ladder and honesty about
ceilings (not an exhaustive bibliography):

1. **Kovalchik (2016)** — *Searching for the GOAT of tennis win
   prediction*, Journal of Quantitative Analysis in Sports.
   Compares published forecasting methods; Elo / 538-style approaches
   competitive with bookmakers on ATP.
   https://doi.org/10.1515/jqas-2015-0059
2. **Angelini, Candila & De Angelis (2022)** — *Weighted Elo rating for
   tennis match predictions*, European Journal of Operational Research.
   WElo (scoreline-weighted Elo) outperforms standard Elo on large
   ATP/WTA samples.
   https://doi.org/10.1016/j.ejor.2021.04.011
3. **McHale & Morton (2011)** — *A Bradley-Terry type model for
   forecasting tennis match results*, International Journal of
   Forecasting. Surface-aware paired comparison; strong pre-Elo
   forecasting baseline.
   https://doi.org/10.1016/j.ijforecast.2010.04.004
4. **Forrest & McHale** — favorite–longshot bias in tennis betting
   markets (see also discussion in McHale & Morton). Markets are not
   perfectly calibrated at extremes; still a hard benchmark after overround.
   https://doi.org/10.1080/00036840500428112
5. **Wilkens (2021)** — *Sports prediction and betting models in the
   machine learning age: the case of tennis*, Journal of Sports
   Analytics. Accuracy ceiling ~70%; most information already in
   betting markets; long-horizon betting returns often negative.
   https://doi.org/10.3233/JSA-200463
   (SSRN: https://papers.ssrn.com/sol3/papers.cfm?abstract_id=3506302)
6. **Surface-adjusted Elo (JQAS line)** — e.g. Vaughan Williams et al.
   (2021), *How well do Elo-based ratings predict professional tennis
   matches?* — surface Elo especially useful for men’s forecasting
   alongside market odds.
   https://doi.org/10.1515/jqas-2020-0089
7. **FiveThirtyEight tennis Elo** — public methodology for career Elo
   with match-count-dependent K and Slam weighting (implementation
   reference, not a paper).
   https://fivethirtyeight.com/features/serena-williams-and-the-difference-between-all-time-great-and-the-greatest-of-all-time/
8. **Mid-match / in-play literature** — point- and game-based live
   models exist in the academic/practitioner literature, but **this
   vertical treats set-loss / live entry as unproven for Kalshi ROI
   until T-M7.5 shows otherwise.** Do not ship live mid-match trading
   on vibes.

## 9. Document map (tennis)

| File | Purpose |
| --- | --- |
| `TENNIS_PLAN.md` | This file — architecture + milestones |
| `TENNIS_TASKS.md` | Checkbox work items (`T0-*` … `T9-*`) |
| `agents/tennis_agent.md` | Tennis vertical agent overview |
| `docs/tennis/` | Spikes, discovery JSON, validation artifacts |
| `PLAN.md` / `TASKS.md` | MLS soccer stack — do not overwrite |
