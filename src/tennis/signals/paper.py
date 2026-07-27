"""Paper-trade simulator for tennis — no live orders (T5-2 / T5-4)."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from decimal import Decimal
from typing import Sequence

from markets.models import MarketSnapshot
from signals.timing import EntryTimingPolicy
from tennis.features.builder import TennisMatchRecord
from tennis.markets.models import TennisContractOutcome, TennisMarketMatchMapping
from tennis.signals.edge import (
    EdgeComputationError,
    compute_edge,
    select_executable_yes_quote,
)
from tennis.signals.entry import EntryPolicy
from tennis.signals.exit import ExitPolicy, exit_pnl, settlement_pnl
from tennis.signals.models import (
    EdgeObservation,
    PaperFill,
    PositionState,
    Prediction,
)


@dataclass(frozen=True)
class PaperConfig:
    contracts_per_trade: int
    min_ask_depth: int
    entry: EntryPolicy
    exit: ExitPolicy
    timing: EntryTimingPolicy = field(default_factory=EntryTimingPolicy)

    def __post_init__(self) -> None:
        if self.contracts_per_trade < 1:
            raise ValueError("contracts_per_trade must be >= 1")
        if self.min_ask_depth < 1:
            raise ValueError("min_ask_depth must be >= 1")

    @classmethod
    def from_settings(cls, settings: object) -> PaperConfig:
        return cls(
            contracts_per_trade=int(getattr(settings, "paper_contracts_per_trade")),
            min_ask_depth=int(getattr(settings, "paper_min_ask_depth")),
            entry=EntryPolicy.from_settings(settings),
            exit=ExitPolicy.from_settings(settings),
            timing=EntryTimingPolicy.from_settings(settings),
        )

    def to_payload(self) -> dict[str, object]:
        return {
            "contracts_per_trade": self.contracts_per_trade,
            "min_ask_depth": self.min_ask_depth,
            "entry": self.entry.to_payload(),
            "exit": self.exit.to_payload(),
            "timing": self.timing.to_payload(),
        }


@dataclass
class PaperSimulationResult:
    positions: list[PositionState] = field(default_factory=list)
    fills: list[PaperFill] = field(default_factory=list)
    edges: list[EdgeObservation] = field(default_factory=list)
    entry_signals_fired: int = 0
    fills_accepted: int = 0
    fills_rejected: int = 0


def ask_depth(snapshot: MarketSnapshot) -> int | None:
    """Best-effort ask depth from order_book_summary when present."""
    summary = snapshot.order_book_summary
    if not isinstance(summary, dict):
        return None
    for key in ("yes_ask_depth", "ask_depth", "depth"):
        value = summary.get(key)
        if value is not None:
            return int(value)
    yes_asks = summary.get("yes_asks") or summary.get("asks")
    if isinstance(yes_asks, list) and yes_asks:
        first = yes_asks[0]
        if isinstance(first, dict) and "quantity" in first:
            return int(first["quantity"])
        if isinstance(first, (list, tuple)) and len(first) >= 2:
            return int(first[1])
    return None


class PaperSimulator:
    """Chronological paper backtest over mapped snapshots — never places orders."""

    def __init__(self, config: PaperConfig) -> None:
        self.config = config

    def run(
        self,
        *,
        predictions: Sequence[Prediction],
        mappings: Sequence[TennisMarketMatchMapping],
        snapshots_by_ticker: dict[str, list[MarketSnapshot]],
        matches_by_id: dict[str, TennisMatchRecord],
        uncertainty_by_prediction: dict[tuple[str, str, datetime], float] | None = None,
    ) -> PaperSimulationResult:
        result = PaperSimulationResult()
        mapping_by_ticker = {m.market_ticker: m for m in mappings}
        open_positions: dict[str, PositionState] = {}

        events: list[tuple[datetime, str, MarketSnapshot]] = []
        for ticker, snaps in snapshots_by_ticker.items():
            for snap in snaps:
                events.append((snap.observed_at, ticker, snap))
        events.sort(key=lambda item: (item[0], item[1]))

        last_prekickoff_at: dict[str, datetime] = {}
        for observed_at, ticker, _snapshot in events:
            mapping = mapping_by_ticker.get(ticker)
            if mapping is None or mapping.match_id is None:
                continue
            match = matches_by_id.get(mapping.match_id)
            if match is None or observed_at >= match.scheduled_start_at:
                continue
            prev = last_prekickoff_at.get(ticker)
            if prev is None or observed_at >= prev:
                last_prekickoff_at[ticker] = observed_at

        predictions_by_match = {
            (p.match_id, p.model_version): p for p in predictions
        }

        for observed_at, ticker, snapshot in events:
            mapping = mapping_by_ticker.get(ticker)
            if mapping is None or mapping.match_id is None:
                continue
            match = matches_by_id.get(mapping.match_id)
            if match is None:
                continue
            if observed_at >= match.scheduled_start_at:
                continue

            to_close = [
                key
                for key, pos in open_positions.items()
                if pos.market_ticker == ticker and pos.status == "open"
            ]
            for key in to_close:
                pos = open_positions[key]
                pred = predictions_by_match.get((pos.match_id, pos.model_version))
                if pred is None or mapping.contract_outcome is None:
                    continue
                model_p = pred.probability_for(mapping.contract_outcome)
                signal = self.config.exit.evaluate(
                    pos,
                    snapshot=snapshot,
                    model_probability=model_p,
                    now=observed_at,
                )
                if not signal.should_exit or signal.liquidation_price is None:
                    continue
                assert signal.exit_fee is not None and signal.reason is not None
                fill = self._try_exit_fill(
                    pos, snapshot, signal.liquidation_price, signal.exit_fee
                )
                result.fills.append(fill)
                if not fill.accepted:
                    result.fills_rejected += 1
                    continue
                result.fills_accepted += 1
                pos.status = "exited"
                pos.exit_observed_at = observed_at
                pos.exit_price = signal.liquidation_price
                pos.exit_fee = signal.exit_fee
                pos.exit_reason = signal.reason
                pos.realized_pnl = exit_pnl(
                    contracts=pos.contracts,
                    entry_price=pos.entry_price,
                    entry_fee=pos.entry_fee,
                    exit_price=signal.liquidation_price,
                    exit_fee=signal.exit_fee,
                )
                del open_positions[key]
                result.positions.append(pos)

            is_last = last_prekickoff_at.get(ticker) == observed_at
            if not self.config.timing.allows_entry_at(
                observed_at=observed_at,
                kickoff_at=match.scheduled_start_at,
                is_last_prekickoff_snapshot=is_last,
            ):
                continue
            pred_candidates = [
                p
                for p in predictions
                if p.match_id == mapping.match_id and p.predicted_at <= observed_at
            ]
            if not pred_candidates:
                continue
            prediction = max(pred_candidates, key=lambda p: p.predicted_at)
            already_open = any(
                p.market_ticker == ticker and p.status == "open"
                for p in open_positions.values()
            )
            if already_open:
                continue
            already_traded = any(
                p.market_ticker == ticker and p.match_id == mapping.match_id
                for p in result.positions
            )
            if already_traded:
                continue

            uncertainty_key = (
                prediction.match_id,
                prediction.model_version,
                prediction.predicted_at,
            )
            uncertainty = (
                (uncertainty_by_prediction or {}).get(uncertainty_key)
                or prediction.uncertainty_for(mapping.contract_outcome or "player_a")
                or self.config.entry.uncertainty_margin
            )
            try:
                edge = compute_edge(
                    prediction=prediction,
                    mapping=mapping,
                    snapshot=snapshot,
                    uncertainty=float(uncertainty),
                )
            except EdgeComputationError:
                continue
            result.edges.append(edge)
            entry = self.config.entry.evaluate(edge)
            if not entry.should_enter:
                continue
            result.entry_signals_fired += 1

            trade_key = (
                f"tennis-paper-{mapping.match_id}-{ticker}-"
                f"{prediction.model_version}-{_iso_compact(observed_at)}"
            )
            fill = self._try_entry_fill(
                trade_key=trade_key,
                snapshot=snapshot,
                edge=edge,
            )
            result.fills.append(fill)
            if not fill.accepted:
                result.fills_rejected += 1
                rejected = PositionState(
                    trade_key=trade_key,
                    match_id=mapping.match_id,
                    market_ticker=ticker,
                    contract_outcome=edge.contract_outcome,
                    model_version=prediction.model_version,
                    contracts=self.config.contracts_per_trade,
                    entry_observed_at=observed_at,
                    entry_price=edge.quote_price,
                    entry_fee=edge.taker_fee,
                    entry_break_even=edge.break_even_probability,
                    entry_model_probability=edge.model_probability,
                    entry_conservative_edge=edge.conservative_edge,
                    kickoff_at=match.scheduled_start_at,
                    status="rejected",
                    policy_payload=self.config.to_payload(),
                )
                result.positions.append(rejected)
                continue

            result.fills_accepted += 1
            position = PositionState(
                trade_key=trade_key,
                match_id=mapping.match_id,
                market_ticker=ticker,
                contract_outcome=edge.contract_outcome,
                model_version=prediction.model_version,
                contracts=self.config.contracts_per_trade,
                entry_observed_at=observed_at,
                entry_price=edge.quote_price,
                entry_fee=edge.taker_fee,
                entry_break_even=edge.break_even_probability,
                entry_model_probability=edge.model_probability,
                entry_conservative_edge=edge.conservative_edge,
                kickoff_at=match.scheduled_start_at,
                status="open",
                policy_payload=self.config.to_payload(),
            )
            open_positions[trade_key] = position

        for pos in list(open_positions.values()):
            match = matches_by_id[pos.match_id]
            settled = self._settle(pos, match)
            result.positions.append(settled)
            result.fills.append(
                PaperFill(
                    trade_key=pos.trade_key,
                    fill_key=f"{pos.trade_key}-settlement",
                    fill_role="settlement",
                    observed_at=match.scheduled_start_at,
                    price=(
                        Decimal("1")
                        if settled.settlement_outcome == pos.contract_outcome
                        else Decimal("0")
                    ),
                    fee=Decimal("0"),
                    contracts=pos.contracts,
                    accepted=True,
                )
            )
            result.fills_accepted += 1

        for pos in result.positions:
            if pos.status == "exited" and pos.held_to_settlement_pnl is None:
                match = matches_by_id.get(pos.match_id)
                if match is not None and match.is_finished:
                    won = _outcome_won(match, pos.contract_outcome)
                    pos.held_to_settlement_pnl = settlement_pnl(
                        contracts=pos.contracts,
                        entry_price=pos.entry_price,
                        entry_fee=pos.entry_fee,
                        won=won,
                    )

        return result

    def _try_entry_fill(
        self,
        *,
        trade_key: str,
        snapshot: MarketSnapshot,
        edge: EdgeObservation,
    ) -> PaperFill:
        quote = select_executable_yes_quote(snapshot)
        if quote is None:
            return PaperFill(
                trade_key=trade_key,
                fill_key=f"{trade_key}-entry",
                fill_role="entry",
                observed_at=snapshot.observed_at,
                price=Decimal("0"),
                fee=Decimal("0"),
                contracts=self.config.contracts_per_trade,
                accepted=False,
                rejection_reason="missing_quote",
                quote_payload={},
            )
        depth = ask_depth(snapshot)
        if depth is not None and depth < self.config.min_ask_depth:
            return PaperFill(
                trade_key=trade_key,
                fill_key=f"{trade_key}-entry",
                fill_role="entry",
                observed_at=snapshot.observed_at,
                price=quote.price,
                fee=quote.fee,
                contracts=self.config.contracts_per_trade,
                accepted=False,
                rejection_reason="insufficient_depth",
                quote_payload={"ask_depth": depth},
            )
        if depth is None and snapshot.order_book_summary is not None:
            return PaperFill(
                trade_key=trade_key,
                fill_key=f"{trade_key}-entry",
                fill_role="entry",
                observed_at=snapshot.observed_at,
                price=quote.price,
                fee=quote.fee,
                contracts=self.config.contracts_per_trade,
                accepted=False,
                rejection_reason="unreadable_depth",
                quote_payload=dict(snapshot.order_book_summary),
            )
        return PaperFill(
            trade_key=trade_key,
            fill_key=f"{trade_key}-entry",
            fill_role="entry",
            observed_at=snapshot.observed_at,
            price=quote.price,
            fee=quote.fee,
            contracts=self.config.contracts_per_trade,
            accepted=True,
            quote_payload={
                "quote_side": edge.quote_side,
                "ask_depth": depth,
            },
        )

    def _try_exit_fill(
        self,
        position: PositionState,
        snapshot: MarketSnapshot,
        price: Decimal,
        fee: Decimal,
    ) -> PaperFill:
        if snapshot.yes_bid is None and snapshot.yes_bid_close is None:
            return PaperFill(
                trade_key=position.trade_key,
                fill_key=(
                    f"{position.trade_key}-exit-{_iso_compact(snapshot.observed_at)}"
                ),
                fill_role="exit",
                observed_at=snapshot.observed_at,
                price=Decimal("0"),
                fee=Decimal("0"),
                contracts=position.contracts,
                accepted=False,
                rejection_reason="missing_bid",
            )
        return PaperFill(
            trade_key=position.trade_key,
            fill_key=f"{position.trade_key}-exit-{_iso_compact(snapshot.observed_at)}",
            fill_role="exit",
            observed_at=snapshot.observed_at,
            price=price,
            fee=fee,
            contracts=position.contracts,
            accepted=True,
        )

    def _settle(
        self, position: PositionState, match: TennisMatchRecord
    ) -> PositionState:
        if not match.is_finished or match.winner_player_id is None:
            position.status = "open"
            return position
        won = _outcome_won(match, position.contract_outcome)
        pnl = settlement_pnl(
            contracts=position.contracts,
            entry_price=position.entry_price,
            entry_fee=position.entry_fee,
            won=won,
        )
        position.status = "settled"
        position.settled_at = match.scheduled_start_at
        position.settlement_outcome = _settlement_outcome(match)
        position.realized_pnl = pnl
        position.held_to_settlement_pnl = pnl
        position.exit_reason = "settlement"
        return position


def _settlement_outcome(match: TennisMatchRecord) -> TennisContractOutcome | None:
    if match.winner_player_id is None:
        return None
    if match.winner_player_id == match.player_a_id:
        return "player_a"
    if match.winner_player_id == match.player_b_id:
        return "player_b"
    return None


def _outcome_won(
    match: TennisMatchRecord, contract_outcome: TennisContractOutcome
) -> bool:
    settled = _settlement_outcome(match)
    return settled is not None and settled == contract_outcome


def _iso_compact(value: datetime) -> str:
    return value.astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
