"""Parameterized exit policy and pre-kickoff position management (M5-3)."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal

from markets.implied import kalshi_taker_fee
from markets.models import MarketSnapshot
from signals.edge import select_executable_yes_bid, select_executable_yes_quote
from signals.models import ExitSignal, PositionState


@dataclass(frozen=True)
class ExitPolicy:
    """Pre-kickoff exits only: edge evaporated or profit lock.

    Liquidation uses YES bid minus exit taker fee. Post-kickoff snapshots
    never trigger an exit — settlement handles those positions.

    ``force_hold=True`` disables early exits (M7-R4 hold-to-settlement baseline).
    """

    exit_edge_floor: float
    profit_lock_dollars: float
    uncertainty_margin: float
    force_hold: bool = False

    def __post_init__(self) -> None:
        if self.profit_lock_dollars < 0.0:
            raise ValueError("profit_lock_dollars must be >= 0")
        if not 0.0 <= self.uncertainty_margin <= 1.0:
            raise ValueError("uncertainty_margin must be within [0, 1]")

    @classmethod
    def from_settings(cls, settings: object) -> ExitPolicy:
        return cls(
            exit_edge_floor=float(getattr(settings, "signal_exit_edge_floor")),
            profit_lock_dollars=float(getattr(settings, "signal_profit_lock_dollars")),
            uncertainty_margin=float(getattr(settings, "signal_uncertainty_margin")),
            force_hold=bool(getattr(settings, "signal_exit_force_hold", False)),
        )

    def to_payload(self) -> dict[str, float | bool]:
        return {
            "exit_edge_floor": self.exit_edge_floor,
            "profit_lock_dollars": self.profit_lock_dollars,
            "uncertainty_margin": self.uncertainty_margin,
            "force_hold": self.force_hold,
        }

    def evaluate(
        self,
        position: PositionState,
        *,
        snapshot: MarketSnapshot,
        model_probability: float,
        now: datetime | None = None,
    ) -> ExitSignal:
        observed = now or snapshot.observed_at
        if observed >= position.kickoff_at:
            return ExitSignal(
                should_exit=False,
                reason=None,
                liquidation_price=None,
                exit_fee=None,
                unrealized_pnl_per_contract=None,
            )
        if self.force_hold:
            return ExitSignal(
                should_exit=False,
                reason=None,
                liquidation_price=None,
                exit_fee=None,
                unrealized_pnl_per_contract=None,
            )

        bid_quote = select_executable_yes_bid(snapshot)
        if bid_quote is None:
            return ExitSignal(
                should_exit=False,
                reason=None,
                liquidation_price=None,
                exit_fee=None,
                unrealized_pnl_per_contract=None,
            )

        # Net proceeds from selling YES at bid after exit fee.
        liquidation = bid_quote.price
        exit_fee = bid_quote.fee
        entry_cost = position.entry_price + position.entry_fee
        unrealized = float(liquidation - exit_fee - entry_cost)

        if unrealized >= self.profit_lock_dollars:
            return ExitSignal(
                should_exit=True,
                reason="profit_lock",
                liquidation_price=liquidation,
                exit_fee=exit_fee,
                unrealized_pnl_per_contract=unrealized,
            )

        ask_quote = select_executable_yes_quote(snapshot)
        if ask_quote is not None:
            lower = max(0.0, model_probability - self.uncertainty_margin)
            conservative = lower - float(ask_quote.break_even)
            if conservative <= self.exit_edge_floor:
                return ExitSignal(
                    should_exit=True,
                    reason="edge_evaporated",
                    liquidation_price=liquidation,
                    exit_fee=exit_fee,
                    unrealized_pnl_per_contract=unrealized,
                )

        return ExitSignal(
            should_exit=False,
            reason=None,
            liquidation_price=liquidation,
            exit_fee=exit_fee,
            unrealized_pnl_per_contract=unrealized,
        )


def settlement_pnl(
    *,
    contracts: int,
    entry_price: Decimal,
    entry_fee: Decimal,
    won: bool,
) -> Decimal:
    """YES settlement: win pays $1 per contract; loss pays $0. Both keep entry fee."""
    payout = Decimal(contracts) if won else Decimal(0)
    cost = (entry_price + entry_fee) * contracts
    return payout - cost


def exit_pnl(
    *,
    contracts: int,
    entry_price: Decimal,
    entry_fee: Decimal,
    exit_price: Decimal,
    exit_fee: Decimal,
) -> Decimal:
    proceeds = (exit_price - exit_fee) * contracts
    cost = (entry_price + entry_fee) * contracts
    return proceeds - cost


def exit_fee_for_price(price: Decimal, contracts: int = 1) -> Decimal:
    return kalshi_taker_fee(price, contracts)
