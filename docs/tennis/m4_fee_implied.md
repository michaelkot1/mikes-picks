# T4-4 — Tennis fee-aware implied probability

## Fee assumption

Reuse `markets.implied` general-market **7%** taker fee:

```
fee = ceil_to_cent(0.07 * C * P * (1 - P))
break_even_yes = P + fee(P, 1)
```

**Gap:** `TENNISMATCH.pdf` is not in this repository. Owner should confirm
whether Kalshi tennis match markets use the general schedule or a special
rate before live sizing. Until then, code documents this assumption via
`tennis.markets.implied.FEE_NOTE`.

## Binary construction rule (v1)

For a mapped match, take the live (or archived) snapshot on the
**player_a** YES contract (`contract_outcome == player_a`) and compute:

```
P(player_a wins) = snapshot_implied_yes(player_a_snapshot)
                 = break_even_yes_probability(yes_ask)
```

Do **not** renormalize player_a and player_b break-evens into a pair for v1.
Each side's executable ask already embeds its fee; renormalizing would
understate the cost of the contract we actually buy.

Helper: `tennis.markets.implied.binary_implied_player_a_wins`.
