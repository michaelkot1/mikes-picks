"""Fee-adjusted market-implied probabilities from Kalshi snapshots.

Modeling choice (M4-5): for 1X2 evaluation we use **fee-adjusted break-even
probabilities**, not raw prices. Kalshi charges a taker fee of
``ceil_to_cent(0.07 * C * P * (1 - P))`` per general-market trade (MLS
markets use the general 7% rate). Buying YES at price P for one contract
only profits if the true win probability exceeds ``P + fee(P, 1)``, so that
sum is the market-implied probability our models must beat.

These are pure functions; wiring into the backtest happens in M5.
"""

from __future__ import annotations

from decimal import ROUND_CEILING, Decimal

from markets.models import MarketSnapshot

FEE_RATE = Decimal("0.07")
_CENT = Decimal("0.01")


def kalshi_taker_fee(price: Decimal, contracts: int = 1) -> Decimal:
    """Taker fee in dollars: ceil_to_cent(0.07 * C * P * (1-P)).

    ``price`` is the contract price in dollars (0 < P < 1 trades; endpoints
    are fee-free because P*(1-P) = 0).
    """
    if contracts < 1:
        raise ValueError("contracts must be >= 1")
    if price < 0 or price > 1:
        raise ValueError("price must be within [0, 1] dollars")
    raw = FEE_RATE * contracts * price * (Decimal(1) - price)
    return raw.quantize(_CENT, rounding=ROUND_CEILING)


def break_even_yes_probability(ask_price: Decimal) -> Decimal:
    """Minimum true YES probability that makes buying at ``ask_price`` +EV.

    Per contract: cost = P + fee, payout = 1. Expected value is positive
    only when true_prob > P + fee(P, 1).
    """
    return ask_price + kalshi_taker_fee(ask_price, 1)


def snapshot_implied_yes(snapshot: MarketSnapshot) -> Decimal | None:
    """Fee-adjusted implied YES probability for one snapshot.

    Price-selection policy: the live ``yes_ask`` is the executable taker
    price, so it wins when present; archived candles fall back to
    ``yes_ask_close`` (the last executable ask of the period) and finally
    ``price_close`` (last trade — a weaker proxy that understates entry
    cost). Returns None when no usable price exists.
    """
    price = snapshot.yes_ask or snapshot.yes_ask_close or snapshot.price_close
    if price is None:
        return None
    return break_even_yes_probability(price)


def combine_1x2(
    home_yes: Decimal,
    draw_yes: Decimal | None,
    away_yes: Decimal | None,
) -> tuple[float, float, float] | None:
    """Combine per-outcome break-even probabilities into a normalized 1X2.

    - All three markets present: divide by their sum (removes the fee/spread
      overround).
    - No draw market (Kalshi may not list one): the draw probability is the
      residual ``1 - home - away``; if fees push home+away above 1 there is
      no residual left, so renormalize home/away only and report draw = 0.
    - Without an away market a 1X2 vector cannot be formed: returns None.
    """
    if away_yes is None:
        return None
    if home_yes <= 0 or away_yes <= 0 or (draw_yes is not None and draw_yes <= 0):
        return None

    if draw_yes is not None:
        total = home_yes + draw_yes + away_yes
        return (
            float(home_yes / total),
            float(draw_yes / total),
            float(away_yes / total),
        )

    pair_total = home_yes + away_yes
    if pair_total >= 1:
        return (float(home_yes / pair_total), 0.0, float(away_yes / pair_total))
    return (float(home_yes), float(1 - pair_total), float(away_yes))
