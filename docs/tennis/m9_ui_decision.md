# T-M9 UI tech decision

**Date:** 2026-07-27  
**Status:** adopted  
**Milestone:** T-M9 — Live odds display

## Choice

**Streamlit** under `src/tennis/display/`, launched as:

```bash
uv run python -m tennis.display
# equivalent:
uv run streamlit run src/tennis/display/app.py --server.port 8010
```

**Port:** `8010` (fixed for this milestone; do not collide with MLS apps).

## Rationale

- Same Python stack as tennis CLIs / board assembly — one process can call
  shared `assemble_board` + refresh helpers without a frontend build.
- Tables, filters, and a model selector are cheap; ~15–30s refresh fits
  Streamlit fragments / timed rerun.
- Good enough for an internal ops board.

## Constraints (non-negotiable)

- **Display-only** — no order buttons, no execute UI, no enable-flag toggle.
- **`tennis_live_orders` stays false** — T-M9 never flips it.
- **Service-role only** — no browser → Supabase; secrets stay in `.env` /
  the server process.
- Reuse T-M6 board math / `EntryPolicy` — do not fork edge calculation.
- Stage 2 set-loss trading stays parked (T-M7.5 NO-GO).

## Owner override

FastAPI + simple server-rendered HTML (or HTMX) is acceptable if Streamlit’s
look/refresh model is rejected. Same read assembly and security rules; do
**not** invent a second parallel data path. Record any override here before
shipping an alternate UI.

## Pointers

| Doc / entry | Live display path |
| --- | --- |
| `TENNIS_PLAN.md` § T-M9 | architecture + exit criteria |
| `TENNIS_TASKS.md` T9-* | checkbox acceptance |
| `agents/tennis_agent.md` | `python -m tennis.display` |
| This file | tech decision + launch |
| `docs/tennis/m9_live_edge_policy.md` | post-kickoff honesty |
| `docs/tennis/m9_display_smoke.md` | ops smoke notes |
