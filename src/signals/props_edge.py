"""Fee-adjusted edge for BTTS / main-total YES contracts (M7-R2).

Does not persist to ``edge_observations`` / ``paper_trades`` (DB
``contract_outcome`` still home/draw/away only — owner decision to expand).
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from features.builder import MatchRecord
from markets.models import MarketMatchMapping, MarketSnapshot
from markets.props import PropContract, prop_from_mapping
from models.poisson import PoissonModel
from signals.edge import (
    EdgeComputationError,
    select_executable_yes_quote,
)
from signals.entry import EntryPolicy


@dataclass(frozen=True)
class PropEntrySignal:
    should_enter: bool
    reason: str


@dataclass(frozen=True)
class PropEdgeObservation:
    match_id: str
    market_ticker: str
    prop_label: str
    observed_at: datetime
    kickoff_at: datetime
    model_probability: float
    model_lower_bound: float
    uncertainty: float
    quote_price: Decimal
    taker_fee: Decimal
    break_even_probability: Decimal
    edge: float
    conservative_edge: float
    prop_kind: str
    total_line: float | None = None


def model_probability_for_prop(
    model: PoissonModel,
    match: MatchRecord,
    prop: PropContract,
) -> float:
    if prop.kind == "btts_yes":
        return model.predict_btts(match)
    if prop.kind == "over":
        if prop.line is None:
            raise EdgeComputationError("over prop missing line")
        return model.predict_total(match, prop.line)
    raise EdgeComputationError(f"unsupported prop kind {prop.kind!r}")


def compute_prop_edge(
    *,
    model: PoissonModel,
    match: MatchRecord,
    mapping: MarketMatchMapping,
    snapshot: MarketSnapshot,
    uncertainty: float,
) -> PropEdgeObservation:
    if mapping.mapping_status != "mapped" or mapping.match_id is None:
        raise EdgeComputationError("prop mapping is not mapped")
    if mapping.match_id != match.id:
        raise EdgeComputationError("prop match_id mismatch")
    prop = prop_from_mapping(mapping)
    if prop is None:
        raise EdgeComputationError("mapping is not a recognized BTTS/total prop")
    if snapshot.market_ticker != mapping.market_ticker:
        raise EdgeComputationError("snapshot ticker does not match mapping")
    if snapshot.observed_at >= match.kickoff_at:
        raise EdgeComputationError("snapshot is not strictly before kickoff")

    quote = select_executable_yes_quote(snapshot)
    if quote is None:
        raise EdgeComputationError("snapshot has no usable YES ask / close price")
    if not 0.0 <= uncertainty <= 1.0:
        raise EdgeComputationError("uncertainty must be within [0, 1]")

    model_p = model_probability_for_prop(model, match, prop)
    lower = max(0.0, model_p - uncertainty)
    break_even = float(quote.break_even)
    return PropEdgeObservation(
        match_id=match.id,
        market_ticker=mapping.market_ticker,
        prop_label=prop.label,
        observed_at=snapshot.observed_at,
        kickoff_at=match.kickoff_at,
        model_probability=model_p,
        model_lower_bound=lower,
        uncertainty=uncertainty,
        quote_price=quote.price,
        taker_fee=quote.fee,
        break_even_probability=quote.break_even,
        edge=model_p - break_even,
        conservative_edge=lower - break_even,
        prop_kind=prop.kind,
        total_line=prop.line,
    )


def evaluate_prop_entry(
    edge: PropEdgeObservation,
    policy: EntryPolicy,
) -> PropEntrySignal:
    """Apply the same conservative-edge threshold used for 1X2 entries."""
    lower = max(0.0, edge.model_probability - policy.uncertainty_margin)
    conservative = lower - float(edge.break_even_probability)
    if conservative >= policy.min_edge:
        return PropEntrySignal(
            should_enter=True,
            reason=(
                f"prop_conservative_edge={conservative:.4f} "
                f">= min_edge={policy.min_edge:.4f}"
            ),
        )
    return PropEntrySignal(
        should_enter=False,
        reason=(
            f"prop_conservative_edge={conservative:.4f} "
            f"< min_edge={policy.min_edge:.4f}"
        ),
    )
