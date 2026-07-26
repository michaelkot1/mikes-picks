"""Model vs fee-adjusted market edge computation (M5-1).

Edge for a binary Kalshi YES contract:
  edge = model_probability − break_even_yes_probability(executable_ask)
  conservative_edge = model_lower_bound − break_even

Executable ask preference matches ``markets.implied.snapshot_implied_yes``:
live ``yes_ask``, else candle ``yes_ask_close``, else ``price_close``.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Iterable

from markets.implied import break_even_yes_probability, kalshi_taker_fee
from markets.models import (
    ContractOutcome,
    MarketMatchMapping,
    MarketSnapshot,
    snapshots_strictly_before,
)
from signals.models import EdgeObservation, Prediction, QuoteSide

OUTCOME_INDEX = {"home": 0, "draw": 1, "away": 2}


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
        break_even=price - fee,  # net proceeds per contract if sold
    )


def require_1x2_mapping(mapping: MarketMatchMapping) -> ContractOutcome:
    """Reject unmapped, ambiguous, or non-1X2 markets for edge math."""
    if mapping.mapping_status != "mapped":
        raise EdgeComputationError(
            f"mapping status {mapping.mapping_status!r} is not mapped"
        )
    if mapping.match_id is None:
        raise EdgeComputationError("mapped market missing match_id")
    if mapping.contract_type not in {"team_win", "draw"}:
        raise EdgeComputationError(
            f"contract_type {mapping.contract_type!r} is not a 1X2 market"
        )
    if mapping.contract_outcome is None:
        raise EdgeComputationError("mapped 1X2 market missing contract_outcome")
    return mapping.contract_outcome


def compute_edge(
    *,
    prediction: Prediction,
    mapping: MarketMatchMapping,
    snapshot: MarketSnapshot,
    uncertainty: float,
) -> EdgeObservation:
    """Compute one edge observation; raises on invalid inputs."""
    outcome = require_1x2_mapping(mapping)
    if mapping.match_id != prediction.match_id:
        raise EdgeComputationError("prediction match_id does not match mapping")
    if snapshot.market_ticker != mapping.market_ticker:
        raise EdgeComputationError("snapshot ticker does not match mapping")
    if snapshot.match_id is not None and snapshot.match_id != mapping.match_id:
        raise EdgeComputationError("snapshot match_id does not match mapping")
    if snapshot.observed_at >= prediction.kickoff_at:
        raise EdgeComputationError("snapshot is not strictly before kickoff")
    if prediction.predicted_at > snapshot.observed_at:
        # Prediction may be earlier than the quote; later predictions would
        # leak future model updates into an earlier market observation.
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
        },
    )


def edges_for_snapshots(
    *,
    prediction: Prediction,
    mapping: MarketMatchMapping,
    snapshots: Iterable[MarketSnapshot],
    uncertainty: float,
) -> list[EdgeObservation]:
    """Compute edges for every strictly pre-kickoff snapshot with a quote."""
    require_1x2_mapping(mapping)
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
    """Most recent snapshot strictly before kickoff (live board quotes)."""
    eligible = list(snapshots_strictly_before(snapshots, kickoff_at))
    if not eligible:
        return None
    return max(eligible, key=lambda snap: snap.observed_at)


def compute_board_edge(
    *,
    prediction: Prediction,
    mapping: MarketMatchMapping,
    snapshot: MarketSnapshot,
    uncertainty: float,
) -> EdgeObservation:
    """Live decision-board edge: model probs vs current pre-kickoff quote.

    Unlike ``compute_edge``, this does **not** require
    ``predicted_at <= snapshot.observed_at``. The board compares a freshly
    fitted model to the latest market quote; historical edge persistence
    still uses ``compute_edge`` / ``edges_for_snapshots``.
    """
    outcome = require_1x2_mapping(mapping)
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
            "board": True,
        },
    )


def model_vs_market_metrics(
    edges: Iterable[EdgeObservation],
) -> dict[str, float | int]:
    """Aggregate edge stats for backtest ``extra_metrics``."""
    rows = list(edges)
    if not rows:
        return {"edge_observations": 0}
    return {
        "edge_observations": len(rows),
        "mean_edge": sum(row.edge for row in rows) / len(rows),
        "mean_conservative_edge": sum(row.conservative_edge for row in rows)
        / len(rows),
        "positive_edge_rate": sum(1 for row in rows if row.edge > 0) / len(rows),
        "positive_conservative_edge_rate": sum(
            1 for row in rows if row.conservative_edge > 0
        )
        / len(rows),
    }
