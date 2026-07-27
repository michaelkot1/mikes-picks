"""Fee-aware market-implied P(player_a wins) for binary tennis contracts.

Fee assumption (T4-4): reuse ``markets.implied`` general-market 7% taker fee
(``ceil_to_cent(0.07 * C * P * (1-P))``). ``TENNISMATCH.pdf`` is not in this
repo, so tennis-specific fee schedules are unconfirmed — owner should verify
against Kalshi's tennis fee schedule when available.

Binary construction rule (documented choice):
  Use the fee-adjusted break-even YES probability on the **player_a** side
  market (``contract_outcome == player_a``). Do **not** renormalize both
  sides for v1 — each contract's executable ask already embeds its own fee
  cost, and renormalizing would understate entry cost for the side we trade.
"""

from __future__ import annotations

from decimal import Decimal

from markets.implied import break_even_yes_probability, kalshi_taker_fee, snapshot_implied_yes
from markets.models import MarketSnapshot

# Re-export shared helpers so tennis callers have one import surface.
__all__ = [
    "break_even_yes_probability",
    "kalshi_taker_fee",
    "snapshot_implied_yes",
    "binary_implied_player_a_wins",
    "FEE_NOTE",
]

FEE_NOTE = (
    "Assumes Kalshi general-market 7% taker fee via markets.implied; "
    "TENNISMATCH.pdf not in repo — tennis-specific fee unconfirmed."
)


def binary_implied_player_a_wins(
    player_a_snapshot: MarketSnapshot | None,
    *,
    player_b_snapshot: MarketSnapshot | None = None,
) -> Decimal | None:
    """Fee-adjusted market-implied P(player_a wins) from the player_a YES ask.

    ``player_b_snapshot`` is accepted for API symmetry / future renormalize
    experiments but is **ignored** under the documented v1 rule above.
    """
    del player_b_snapshot  # v1: do not renormalize both sides
    if player_a_snapshot is None:
        return None
    return snapshot_implied_yes(player_a_snapshot)
