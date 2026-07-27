# M7-R3 — Market-family prioritization memo

**Status:** recommendation for owner pick — **unsigned**  
**Date:** 2026-07-26  
**Depends:** M4 discovery + M7-R2 prop scoring path  
**Live orders:** none

## Options

| Scope | Families | Intent |
| --- | --- | --- |
| **v1** | `KXMLSGAME` 1X2 only | Smallest live surface; matches existing paper/archive evidence |
| **v1.5** | v1 + `KXMLSBTTS` + main `KXMLSTOTAL` (over 2.5) | Same Poisson joint matrix; fee-adjusted edge on board |
| Later | Spreads (`KXMLSSPREAD`), season-long CUP/EAST/WEST/JOIN | Out of match-betting v1 scope |

## R2 evidence summary

**Implemented (code):**

- Independent Poisson joint matrix → `predict_btts` / `predict_total(line)`
- Map annotate: BTTS → `prop:btts_yes`; totals → `prop:over:{line}`
- **Main total line = 2.5** (Kalshi suffix `-3` / “over 2.5 goals”) — technical default pending owner override
- Board shows BTTS + main total rows **or** explicit `unmapped_btts` / `unmapped_main_total`
- Settled discover/map now includes `KXMLSBTTS` + `KXMLSTOTAL` (spreads still excluded)
- Schema: **do not** expand DB `contract_outcome` beyond home/draw/away without owner approval; props use `mapping_note` + in-memory edge (not persisted to `edge_observations` / `paper_trades`)

**Insufficient for a go on v1.5 trading:**

- Archive paper ledger remains **1X2-only** (prop persistence blocked on schema)
- No settled-candle P&L series yet for BTTS/totals comparable to M6.5 1X2
- Live open `KXMLSGAME` inventory has been zero in prior M6 runs; props may open earlier, but that is inventory luck, not model proof

## Recommendation

1. **Ship execution under v1 (1X2 only)** until M7-0 gates clear — matches the only archive paper numbers we have.
2. **Keep v1.5 engineering warm:** board/map path for BTTS + main total stays on; treat prop BUY as indicator-only.
3. **Promote to v1.5 trading** only after: (a) owner expands `contract_outcome` (or approves parallel prop ledger), (b) settled prop archive + paper report exists, (c) owner checkmark below.
4. **Skip** spreads and season-long markets for match betting.

## Owner pick (checkmark one)

- [ ] **v1** — `KXMLSGAME` 1X2 only for live/paper trading scope
- [ ] **v1.5** — include BTTS + main totals (over 2.5) in trading scope after schema/archive prerequisites
- [ ] **Defer** — leave SPEC §3 provisional; revisit after fuller prop archive

Record the choice in `SPEC.md` §3 when signed.
