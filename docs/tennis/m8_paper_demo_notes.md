# T-M8 paper-live demo notes

**Date:** 2026-07-27 (UTC)  
**Branch / command:** `uv run python -m tennis.ops paper-demo --csv --today 2026-07-27`  
**Live orders:** `tennis_live_orders=false` (unchanged)

## Goal

Show Career Elo vs Kalshi mid for **today’s** tennis markets on paper,
persist predictions, and later score **all** persisted predictions vs
outcomes (`python -m tennis.signals review`) — not only accepted paper
trades. No dashboard; CLI / JSON / CSV only.

## Date-token note (important)

Kalshi tennis event tokens are **YY + MON + DD** (year-first), e.g.
`26JUL27` = **2026-07-27**. An earlier DDMMMYY mis-parse made today look
empty while `26JUL27` markets were open. Parser fixed in discovery;
`--all-open` remains available when the today token is genuinely empty.

## Dry-run result (2026-07-27 UTC — today-token path)

Credentials present: Kalshi key + PEM, `LIVETENNIS_API_KEY`, Supabase.

| Step | Result |
| --- | --- |
| slate `--allow-live` | OK — slate players from `26JUL27` markets; matches upserted **15** |
| map-active | OK — **open_total=90**, **today_filtered=66**; mapped **38**, unmapped **11**, ambiguous **17** |
| snapshot-today | OK — snapshots_appended **66** |
| board `--persist` + CSV | OK — board_rows **61**, BUY **5**, PASS **56**, scheduled_scored **48**; CSV `data/boards/tennis_board_2026-07-27.csv` |
| paper `--persist --report` | OK — positions **0**, fills_accepted **0** (EntryPolicy / snapshot gates) |

**Counts printed by wrapper:**
`markets=66 mapped=38 unmapped=11 board_rows=61 predictions_upserted=48 open_total=90 today_filtered=66 today_rule=utc_calendar_today`

### Sample board (model vs market)

| Match | Side | Model p | Break-even (mkt) | Decision |
| --- | --- | --- | --- | --- |
| Ashlyn Krueger vs Katie Boulter | player_b | 0.477 | 0.42 | **BUY** |
| Janice Tjen vs Rebecca Šramková | player_b | 0.566 | 0.41 | **BUY** |
| Elvina Kalieva vs Katherine Sebov | player_b | 0.479 | 0.36 | **BUY** |
| Frances Tiafoe vs Terence Atmane | player_b | 0.435 | 0.28 | **BUY** |
| Camila Osorio vs Storm Hunter | player_b | 0.499 | 0.31 | **BUY** |
| Tommy Paul vs Kamil Majchrzak | both sides | 0.50 | — | PASS (`no_prekickoff_snapshot`) |

Many mapped rows PASS with `no_prekickoff_snapshot` because kickoff already
passed when the demo snapped books — still useful for model p vs later
review scoring.

### Unmapped `yes_sub_title` (alias / slate remediation — do not guess IDs)

Alex Hernandez, Andres Martin, Ashlyn Krueger, Bernard Tomic, Brandon
Nakashima, Camila Osorio, Caty McNally, Cruz Hewitt, Ekaterina
Alexandrova, Gabriel Diallo, Iryna Shymanovich, Jakub Mensik, Kimberly
Birrell, Marcos Giron, Marina Bassols Ribera, Martin Damm Jr, Qinwen
Zheng, Sloane Stephens, Solana Sierra, Stefanos Tsitsipas, Tatiana
Prozorova, Trevor Svajda, Tristan Boyer, Ugo Humbert, Venus Williams,
Xiyu Wang, Yexin Ma, Zachary Svajda.

(Some names appear here from ambiguous multi-ID aliases or missing
same-day LiveTennis fixtures; mapped sides of the same event can still
produce board rows.)

## Earlier empty-today observation (same calendar day, pre-fix)

Before the YYMMMDD parser fix, a first dry-run reported **0** today-token
markets while **90** open markets existed (tokens like `26JUL27` were
mis-read as 2027). That run also applied remote migration
`create_tennis_predictions_edges_paper`. Superseded by the counts above.

## How to re-run

```bash
# Prefer exact UTC today (default):
uv run python -m tennis.ops paper-demo --csv --today 2026-07-27

# If today-token really is empty but open markets remain:
uv run python -m tennis.ops paper-demo --all-open --csv

# later, after matches finish:
uv run python -m tennis.signals review --day YYYY-MM-DD --include-rows
# alias remediation if unmapped names appear:
uv run python -m tennis.markets map-active --list-unmapped
```

**0 today ≠ no tradeable markets** — check `open_total` vs
`today_filtered` in the wrapper counts, then use `--all-open` only when
deliberate. Do **not** loosen `execute`’s exact-today default.

Do **not** invent aliases or player IDs from ticker crumbs — use the
printed `yes_sub_title` list and add aliases deliberately.

## Modeling note (demo signal)

Career Elo board vs fee-adjusted Kalshi mid. Prefer Brier / log loss and
calibration vs market over raw accuracy. Paper only until paper gates +
owner sign-off clear live.
