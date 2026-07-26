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
| `paper_contracts_per_trade` | `1` | Paper size (not live size) |
| `paper_min_ask_depth` | `1` | Reject paper fills below this ask depth |

**TODO (owner):** numeric go/no-go thresholds and a meaningful evaluation
window for flipping the M5 recommendation off provisional no-go. Research
tasks M7-R1 / M7-R4 may revise entry timing and exit floors before that.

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

## 3. Market families (placeholder)

**TODO (owner / M7-R3):** v1 = `KXMLSGAME` 1X2 only; v1.5 = + BTTS / main
totals. Spreads and season-long CUP/EAST/WEST/JOIN out of match-betting scope.

---

## 4. Open owner decisions

See `TASKS.md` → Open items / notes (M6 exit via archive, thresholds,
bankroll, market families, paper window). Until those are signed here,
execution stays dry-run-first with `live_orders=false`.
