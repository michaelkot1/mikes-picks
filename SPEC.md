# Mikes Picks — Product Spec

Owner-owned product policy. This file is the source of truth for thresholds,
bankroll/risk limits, and go/no-go criteria once the owner signs them.

**Review status:** UNSIGNED — values marked **PROVISIONAL / TODO (owner)** are
loadable defaults for engineering only. They are **not** final trading policy
and must not be treated as owner go for live money.

Related artifacts:

- `docs/m5_go_no_go_recommendation.md` — provisional no-go for live execution
- `PLAN.md` §M7 — gates before order placement
- `TASKS.md` M7 — research + execution checklist

---

## 1. Signal thresholds (M5 defaults → product policy)

Until the owner replaces these, runtime defaults match M5 conservative
placeholders in `src/settings.py` / `.env.example`:

| Setting | Provisional default | Role |
| --- | --- | --- |
| `signal_min_entry_edge` | `0.03` | Min conservative edge to BUY |
| `signal_uncertainty_margin` | `0.02` | Subtracted from model prob for lower bound |
| `signal_exit_edge_floor` | `0.0` | Exit when conservative edge ≤ floor |
| `signal_profit_lock_dollars` | `0.05` | Exit when unrealized P&L/contract ≥ this |
| `signal_entry_timing_mode` | `first_signal` | `first_signal` / `always_late` / `window` |
| `signal_entry_min_hours_to_kickoff` | unset (`None`) | Lower hours-to-kickoff bound |
| `signal_entry_max_hours_to_kickoff` | unset (`None`) | Upper hours-to-kickoff bound |
| `signal_exit_force_hold` | `false` | Research/hold baseline (M7-R4) |
| `paper_contracts_per_trade` | `1` | Paper size (not live size) |
| `paper_min_ask_depth` | `1` | Reject paper fills below this ask depth |

### 1.1 Entry timing (M7-R1 research → provisional)

Research note: `docs/m7_r1_entry_timing.md` (archive model
`poisson-independent-v1-archive`, 2026-07-26).

- Runtime stays **unbounded** `first_signal` for baseline comparability.
- **Proposed owner default after sign-off:** `first_signal` with
  `signal_entry_max_hours_to_kickoff=24` (and min `0`).
- Research-best on the thin archive sample was `[0, 6]` hours (still
  negative P&L; n≈6). Always-late did not win.
- **TODO (owner):** accept 0–24h, accept 0–6h, or keep unbounded.

### 1.2 Exit floors / profit-lock (M7-R4 research → provisional)

Research note: `docs/m7_r4_exit_policy.md`.

- Keep provisional **`signal_exit_edge_floor=0.0`** and
  **`signal_profit_lock_dollars=0.05`** — beat force-hold by **+0.15** net
  on the 8-trade archive sample (candle proxy; hit rate 0).
- Edge-evaporated exits drove the gain; profit-lock alone did not fire.
- **TODO (owner):** accept these floors/lock, or defer early exits until
  live books replace candle proxies.

**TODO (owner):** numeric go/no-go thresholds and a meaningful evaluation
window for flipping the M5 recommendation off provisional no-go.

Cross-link: live order size uses **risk** keys below (M7-1), not
`paper_contracts_per_trade`. Paper and live sizing stay decoupled.

---

## 2. Bankroll and risk policy (M7-1)

All numbers below are **PROVISIONAL / TODO (owner)** — safe engineering
defaults so keys exist and load. Owner must review and replace before any
supervised live session.

### 2.1 Max contracts per order

- **Policy intent:** Cap size of any single order.
- **Settings key:** `risk_max_contracts`
- **Provisional default:** `1`
- **TODO (owner):** final per-order contract cap.

### 2.2 Max notional per order

- **Policy intent:** Cap dollars at risk for a single order
  (`count × limit price`).
- **Settings key:** `risk_max_notional_dollars`
- **Provisional default:** `10.0`
- **TODO (owner):** final notional cap (and whether it is per order vs per day).

### 2.3 Max concurrent open positions

- **Policy intent:** Limit how many open live positions may exist at once.
- **Settings key:** `risk_max_concurrent_positions`
- **Provisional default:** `1`
- **TODO (owner):** final concurrency cap.
- **Enforcement:** wired in settings for M7-2; full pre-order enforcement is
  **M7-3**.

### 2.4 Daily loss limit

- **Policy intent:** Halt new live risk after realized (and optionally
  mark-to-market) daily loss exceeds the limit.
- **Settings key:** `risk_daily_loss_limit_dollars`
- **Provisional default:** `25.0`
- **TODO (owner):** limit amount and whether unrealized P&L counts.
- **Enforcement:** **M7-3**.

### 2.5 Kill-switch triggers

Triggers that must stop new live orders (and later cancel/flatten — M7-3):

| Trigger | Settings / mechanism | Provisional default |
| --- | --- | --- |
| Manual kill | `risk_kill_switch=true` | `false` |
| Live trading disabled | `live_orders=false` (hard default) | `false` |
| Daily loss breach | `risk_daily_loss_limit_dollars` | see §2.4; enforce in M7-3 |
| Concurrent / size breach | max contracts / notional / concurrent | see §2.1–2.3; enforce in M7-3 |

**TODO (owner):** additional triggers (e.g. API auth failures, exchange paused,
model/data staleness) for the ops runbook (M7-5).

### 2.6 Live orders enable (hard gate)

- **Settings key:** `live_orders`
- **Default:** `false` — dry-run only; default path must never POST orders.
- Live placement requires an explicit `live_orders=true` **and** cleared M7
  gates (TASKS M7-0). Flipping this bit is not owner go by itself.

---

## 3. Market families (M7-R3)

Memo: `docs/m7_r3_market_families.md`. Engineering (M7-R2) can score/map
BTTS + main totals; **trading scope is unsigned**.

| Scope | Families | Status |
| --- | --- | --- |
| **v1** (recommended for first live) | `KXMLSGAME` home/draw/away | Default until owner picks otherwise |
| **v1.5** | + `KXMLSBTTS` + main `KXMLSTOTAL` over **2.5** | Board/map ready; paper ledger deferred |
| Out of scope (match betting) | Spreads; season-long CUP/EAST/WEST/JOIN | Skip |

**Technical decisions (not owner product picks):**

- Main total line = **2.5** (Kalshi suffix `-3`).
- DB `contract_outcome` stays `home|draw|away` only until owner approves
  a schema expansion; props use `mapping_note` (`prop:btts_yes` /
  `prop:over:2.5`) and in-memory board edge.

**TODO (owner checkmark — pick one):**

- [ ] **v1** — 1X2 only for trading scope
- [ ] **v1.5** — include BTTS + main totals after schema/archive prerequisites
- [ ] **Defer** — leave provisional; revisit after prop archive paper

---

## 4. Open owner decisions

See `TASKS.md` → Open items / notes (M6 exit via archive, thresholds,
bankroll, market families, paper window). Until those are signed here,
execution stays dry-run-first with `live_orders=false`.
