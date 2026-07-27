"""Model vs fee-adjusted Kalshi edge for binary tennis markets (T5-1).

Edge for a YES contract on ``player_a`` / ``player_b``:
  edge = model_probability − break_even_yes_probability(executable_ask)
  conservative_edge = model_lower_bound − break_even

Fee helpers come from ``tennis.markets.implied`` (general-market 7% taker;
TENNISMATCH.pdf not in repo — see FEE_NOTE).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Iterable

from markets.models import MarketSnapshot, snapshots_strictly_before
from tennis.markets.implied import FEE_NOTE, break_even_yes_probability, kalshi_taker_fee
from tennis.markets.models import TennisContractOutcome, TennisMarketMatchMapping
from tennis.signals.models import EdgeObservation, Prediction, QuoteSide

__all__ = [
    "FEE_NOTE",
    "QuoteSelection",
    "EdgeComputationError",
    "select_executable_yes_quote",
    "select_executable_yes_bid",
    "require_binary_mapping",
    "compute_edge",
    "compute_board_edge",
    "edges_for_snapshots",
    "latest_prekickoff_snapshot",
]


@dataclass(frozen=True)
class QuoteSelection:
    price: Decimal
    side: QuoteSide
    fee: Decimal
    break_even: Decimal


class EdgeComputationError(ValueError):
    """Raised when a market/prediction cannot produce a valid edge row."""


def select_executable_yes_quote(snapshot: MarketSnapshot) -> QuoteSelection | None:
    """Pick the taker YES entry price and fee-adjusted break-even."""
    if snapshot.yes_ask is not None:
        price, side = snapshot.yes_ask, "yes_ask"
    elif snapshot.yes_ask_close is not None:
        price, side = snapshot.yes_ask_close, "yes_ask_close"
    elif snapshot.price_close is not None:
        price, side = snapshot.price_close, "price_close"
    else:
        return None
    fee = kalshi_taker_fee(price, 1)
    return QuoteSelection(
        price=price,
        side=side,  # type: ignore[arg-type]
        fee=fee,
        break_even=break_even_yes_probability(price),
    )


def select_executable_yes_bid(snapshot: MarketSnapshot) -> QuoteSelection | None:
    """Pick the taker YES exit (liquidation) price: bid minus exit fee."""
    if snapshot.yes_bid is not None:
        price = snapshot.yes_bid
    elif snapshot.yes_bid_close is not None:
        price = snapshot.yes_bid_close
    else:
        return None
    fee = kalshi_taker_fee(price, 1)
    return QuoteSelection(
        price=price,
        side="yes_ask",  # unused for exits; liquidation uses bid
        fee=fee,
        break_even=price - fee,
    )


_BINARY_CONTRACT_TYPES = frozenset({"match_winner", "player_win"})


def require_binary_mapping(mapping: TennisMarketMatchMapping) -> TennisContractOutcome:
    """Reject unmapped, ambiguous, or non-match-winner markets for edge math."""
    if mapping.mapping_status != "mapped":
        raise EdgeComputationError(
            f"mapping status {mapping.mapping_status!r} is not mapped"
        )
    if mapping.match_id is None:
        raise EdgeComputationError("mapped market missing match_id")
    # None contract_type allowed for older rows; primary maps use match_winner.
    if (
        mapping.contract_type is not None
        and mapping.contract_type not in _BINARY_CONTRACT_TYPES
    ):
        raise EdgeComputationError(
            f"contract_type {mapping.contract_type!r} is not a binary match market"
        )
    if mapping.contract_outcome is None:
        raise EdgeComputationError("mapped binary market missing contract_outcome")
    if mapping.contract_outcome not in {"player_a", "player_b"}:
        raise EdgeComputationError(
            f"contract_outcome {mapping.contract_outcome!r} is not player_a/player_b"
        )
    return mapping.contract_outcome


def compute_edge(
    *,
    prediction: Prediction,
    mapping: TennisMarketMatchMapping,
    snapshot: MarketSnapshot,
    uncertainty: float,
) -> EdgeObservation:
    """Compute one edge observation; raises on invalid inputs."""
    outcome = require_binary_mapping(mapping)
    if mapping.match_id != prediction.match_id:
        raise EdgeComputationError("prediction match_id does not match mapping")
    if snapshot.market_ticker != mapping.market_ticker:
        raise EdgeComputationError("snapshot ticker does not match mapping")
    if snapshot.match_id is not None and snapshot.match_id != mapping.match_id:
        raise EdgeComputationError("snapshot match_id does not match mapping")
    if snapshot.observed_at >= prediction.kickoff_at:
        raise EdgeComputationError("snapshot is not strictly before kickoff")
    if prediction.predicted_at > snapshot.observed_at:
        raise EdgeComputationError(
            "prediction predicted_at must be at or before snapshot observed_at"
        )

    quote = select_executable_yes_quote(snapshot)
    if quote is None:
        raise EdgeComputationError("snapshot has no usable YES ask / close price")

    model_p = prediction.probability_for(outcome)
    if not 0.0 <= uncertainty <= 1.0:
        raise EdgeComputationError("uncertainty must be within [0, 1]")
    lower = max(0.0, model_p - uncertainty)
    break_even = float(quote.break_even)
    edge = model_p - break_even
    conservative = lower - break_even
    return EdgeObservation(
        match_id=prediction.match_id,
        market_ticker=mapping.market_ticker,
        contract_outcome=outcome,
        observed_at=snapshot.observed_at,
        kickoff_at=prediction.kickoff_at,
        model_version=prediction.model_version,
        model_probability=model_p,
        model_lower_bound=lower,
        uncertainty=uncertainty,
        quote_price=quote.price,
        quote_side=quote.side,
        taker_fee=quote.fee,
        break_even_probability=quote.break_even,
        edge=edge,
        conservative_edge=conservative,
        prediction_id=prediction.id,
        raw_payload={
            "interval_minutes": snapshot.interval_minutes,
            "volume": str(snapshot.volume),
            "fee_note": FEE_NOTE,
        },
    )


def compute_board_edge(
    *,
    prediction: Prediction,
    mapping: TennisMarketMatchMapping,
    snapshot: MarketSnapshot,
    uncertainty: float,
) -> EdgeObservation:
    """Board edge: freshly-fitted model vs current pre-kickoff quote.

    Unlike ``compute_edge``, this does **not** require
    ``predicted_at <= snapshot.observed_at``. The board compares a freshly
    fitted model to the latest market quote; historical edge persistence
    still uses ``compute_edge`` / ``edges_for_snapshots``.
    """
    outcome = require_binary_mapping(mapping)
    if mapping.match_id != prediction.match_id:
        raise EdgeComputationError("prediction match_id does not match mapping")
    if snapshot.market_ticker != mapping.market_ticker:
        raise EdgeComputationError("snapshot ticker does not match mapping")
    if snapshot.match_id is not None and snapshot.match_id != mapping.match_id:
        raise EdgeComputationError("snapshot match_id does not match mapping")
    if snapshot.observed_at >= prediction.kickoff_at:
        raise EdgeComputationError("snapshot is not strictly before kickoff")

    quote = select_executable_yes_quote(snapshot)
    if quote is None:
        raise EdgeComputationError("snapshot has no usable YES ask / close price")

    model_p = prediction.probability_for(outcome)
    if not 0.0 <= uncertainty <= 1.0:
        raise EdgeComputationError("uncertainty must be within [0, 1]")
    lower = max(0.0, model_p - uncertainty)
    break_even = float(quote.break_even)
    edge = model_p - break_even
    conservative = lower - break_even
    return EdgeObservation(
        match_id=prediction.match_id,
        market_ticker=mapping.market_ticker,
        contract_outcome=outcome,
        observed_at=snapshot.observed_at,
        kickoff_at=prediction.kickoff_at,
        model_version=prediction.model_version,
        model_probability=model_p,
        model_lower_bound=lower,
        uncertainty=uncertainty,
        quote_price=quote.price,
        quote_side=quote.side,
        taker_fee=quote.fee,
        break_even_probability=quote.break_even,
        edge=edge,
        conservative_edge=conservative,
        prediction_id=prediction.id,
        raw_payload={
            "interval_minutes": snapshot.interval_minutes,
            "volume": str(snapshot.volume),
            "fee_note": FEE_NOTE,
        },
    )


def edges_for_snapshots(
    *,
    prediction: Prediction,
    mapping: TennisMarketMatchMapping,
    snapshots: Iterable[MarketSnapshot],
    uncertainty: float,
) -> list[EdgeObservation]:
    """Compute edges for every strictly pre-kickoff snapshot with a quote."""
    require_binary_mapping(mapping)
    edges: list[EdgeObservation] = []
    for snapshot in snapshots_strictly_before(snapshots, prediction.kickoff_at):
        if prediction.predicted_at > snapshot.observed_at:
            continue
        try:
            edges.append(
                compute_edge(
                    prediction=prediction,
                    mapping=mapping,
                    snapshot=snapshot,
                    uncertainty=uncertainty,
                )
            )
        except EdgeComputationError:
            continue
    return edges


def latest_prekickoff_snapshot(
    snapshots: Iterable[MarketSnapshot],
    *,
    kickoff_at: datetime,
) -> MarketSnapshot | None:
    """Most recent snapshot strictly before kickoff."""
    eligible = list(snapshots_strictly_before(snapshots, kickoff_at))
    if not eligible:
        return None
    return max(eligible, key=lambda snap: snap.observed_at)
