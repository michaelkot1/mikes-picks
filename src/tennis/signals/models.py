"""Dataclasses for tennis predictions, edges, and paper ledger rows.

Binary outcomes only: ``player_a`` / ``player_b`` relative to
``tennis_matches.player_a_id`` / ``player_b_id``. Never soccer 1X2.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Any, Literal

from tennis.markets.models import TennisContractOutcome

QuoteSide = Literal["yes_ask", "yes_ask_close", "price_close"]
ExitReason = Literal["edge_evaporated", "profit_lock", "settlement", "hold"]
TradeStatus = Literal["open", "exited", "settled", "rejected"]
FillRole = Literal["entry", "exit", "settlement"]


@dataclass(frozen=True)
class Prediction:
    match_id: str
    model_version: str
    predicted_at: datetime
    kickoff_at: datetime
    p_player_a: float
    p_player_b: float
    uncertainty_player_a: float | None = None
    uncertainty_player_b: float | None = None
    fold_key: str | None = None
    fold_index: int | None = None
    feature_set_version: str | None = None
    source_run_key: str | None = None
    id: str | None = None

    def __post_init__(self) -> None:
        if self.predicted_at >= self.kickoff_at:
            raise ValueError("predicted_at must be strictly before kickoff_at")
        total = self.p_player_a + self.p_player_b
        if abs(total - 1.0) > 1e-6:
            raise ValueError(f"binary probabilities must sum to 1, got {total}")

    def probability_for(self, outcome: TennisContractOutcome) -> float:
        return {"player_a": self.p_player_a, "player_b": self.p_player_b}[outcome]

    def uncertainty_for(self, outcome: TennisContractOutcome) -> float | None:
        return {
            "player_a": self.uncertainty_player_a,
            "player_b": self.uncertainty_player_b,
        }[outcome]

    def to_record(self) -> dict[str, object]:
        record: dict[str, object] = {
            "match_id": self.match_id,
            "model_version": self.model_version,
            "predicted_at": _iso_utc(self.predicted_at),
            "kickoff_at": _iso_utc(self.kickoff_at),
            "p_player_a": self.p_player_a,
            "p_player_b": self.p_player_b,
            "uncertainty_player_a": self.uncertainty_player_a,
            "uncertainty_player_b": self.uncertainty_player_b,
            "fold_key": self.fold_key,
            "fold_index": self.fold_index,
            "feature_set_version": self.feature_set_version,
            "source_run_key": self.source_run_key,
        }
        if self.id is not None:
            record["id"] = self.id
        return record


@dataclass(frozen=True)
class EdgeObservation:
    match_id: str
    market_ticker: str
    contract_outcome: TennisContractOutcome
    observed_at: datetime
    kickoff_at: datetime
    model_version: str
    model_probability: float
    model_lower_bound: float
    uncertainty: float
    quote_price: Decimal
    quote_side: QuoteSide
    taker_fee: Decimal
    break_even_probability: Decimal
    edge: float
    conservative_edge: float
    snapshot_id: str | None = None
    prediction_id: str | None = None
    raw_payload: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if self.observed_at >= self.kickoff_at:
            raise ValueError("edge observed_at must be strictly before kickoff")

    def to_record(self) -> dict[str, object]:
        return {
            "match_id": self.match_id,
            "market_ticker": self.market_ticker,
            "contract_outcome": self.contract_outcome,
            "observed_at": _iso_utc(self.observed_at),
            "kickoff_at": _iso_utc(self.kickoff_at),
            "model_version": self.model_version,
            "model_probability": self.model_probability,
            "model_lower_bound": self.model_lower_bound,
            "uncertainty": self.uncertainty,
            "quote_price": str(self.quote_price),
            "quote_side": self.quote_side,
            "taker_fee": str(self.taker_fee),
            "break_even_probability": str(self.break_even_probability),
            "edge": self.edge,
            "conservative_edge": self.conservative_edge,
            "snapshot_id": self.snapshot_id,
            "prediction_id": self.prediction_id,
            "raw_payload": self.raw_payload,
        }


@dataclass(frozen=True)
class EntrySignal:
    edge: EdgeObservation
    should_enter: bool
    reason: str


@dataclass(frozen=True)
class ExitSignal:
    should_exit: bool
    reason: ExitReason | None
    liquidation_price: Decimal | None
    exit_fee: Decimal | None
    unrealized_pnl_per_contract: float | None = None


@dataclass
class PositionState:
    trade_key: str
    match_id: str
    market_ticker: str
    contract_outcome: TennisContractOutcome
    model_version: str
    contracts: int
    entry_observed_at: datetime
    entry_price: Decimal
    entry_fee: Decimal
    entry_break_even: Decimal
    entry_model_probability: float
    entry_conservative_edge: float
    kickoff_at: datetime
    status: TradeStatus = "open"
    exit_observed_at: datetime | None = None
    exit_price: Decimal | None = None
    exit_fee: Decimal | None = None
    exit_reason: ExitReason | None = None
    settled_at: datetime | None = None
    settlement_outcome: TennisContractOutcome | None = None
    realized_pnl: Decimal | None = None
    held_to_settlement_pnl: Decimal | None = None
    policy_payload: dict[str, Any] = field(default_factory=dict)

    def to_trade_record(self) -> dict[str, object]:
        return {
            "trade_key": self.trade_key,
            "match_id": self.match_id,
            "market_ticker": self.market_ticker,
            "contract_outcome": self.contract_outcome,
            "model_version": self.model_version,
            "side": "buy_yes",
            "contracts": self.contracts,
            "entry_observed_at": _iso_utc(self.entry_observed_at),
            "entry_price": str(self.entry_price),
            "entry_fee": str(self.entry_fee),
            "entry_break_even": str(self.entry_break_even),
            "entry_model_probability": self.entry_model_probability,
            "entry_conservative_edge": self.entry_conservative_edge,
            "exit_observed_at": (
                None
                if self.exit_observed_at is None
                else _iso_utc(self.exit_observed_at)
            ),
            "exit_price": None if self.exit_price is None else str(self.exit_price),
            "exit_fee": None if self.exit_fee is None else str(self.exit_fee),
            "exit_reason": self.exit_reason,
            "settled_at": (
                None if self.settled_at is None else _iso_utc(self.settled_at)
            ),
            "settlement_outcome": self.settlement_outcome,
            "realized_pnl": (
                None if self.realized_pnl is None else str(self.realized_pnl)
            ),
            "held_to_settlement_pnl": (
                None
                if self.held_to_settlement_pnl is None
                else str(self.held_to_settlement_pnl)
            ),
            "status": self.status,
            "policy_payload": self.policy_payload,
        }


@dataclass(frozen=True)
class PaperFill:
    trade_key: str
    fill_key: str
    fill_role: FillRole
    observed_at: datetime
    price: Decimal
    fee: Decimal
    contracts: int
    accepted: bool
    rejection_reason: str | None = None
    quote_payload: dict[str, Any] = field(default_factory=dict)

    def to_record(self) -> dict[str, object]:
        return {
            "trade_key": self.trade_key,
            "fill_key": self.fill_key,
            "fill_role": self.fill_role,
            "observed_at": _iso_utc(self.observed_at),
            "price": str(self.price),
            "fee": str(self.fee),
            "contracts": self.contracts,
            "accepted": self.accepted,
            "rejection_reason": self.rejection_reason,
            "quote_payload": self.quote_payload,
        }


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
