"""T5-1 edge computation tests with synthetic fee-aware quotes."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from markets.models import MarketSnapshot
from tennis.markets.implied import break_even_yes_probability, kalshi_taker_fee
from tennis.markets.models import TennisMarketMatchMapping
from tennis.signals.edge import (
    EdgeComputationError,
    compute_edge,
    require_binary_mapping,
)
from tennis.signals.models import Prediction
from tennis.signals.repository import TennisSignalRepository

from fake_supabase import FakeTennisSupabaseClient

UTC = timezone.utc
KICKOFF = datetime(2026, 7, 19, 19, 30, tzinfo=UTC)
T0 = datetime(2026, 7, 19, 12, 0, tzinfo=UTC)
T1 = datetime(2026, 7, 19, 15, 0, tzinfo=UTC)
T2 = datetime(2026, 7, 19, 18, 0, tzinfo=UTC)


def _prediction(
    *,
    p_a: float = 0.60,
    predicted_at: datetime = T0,
) -> Prediction:
    return Prediction(
        match_id="match-1",
        model_version="tennis-elo-career-v1",
        predicted_at=predicted_at,
        kickoff_at=KICKOFF,
        p_player_a=p_a,
        p_player_b=1.0 - p_a,
    )


def _mapping(
    outcome: str = "player_a",
    *,
    status: str = "mapped",
    contract_type: str = "match_winner",
    ticker: str = "KXATPMATCH-26JUL19ABCD-A",
) -> TennisMarketMatchMapping:
    return TennisMarketMatchMapping(
        market_ticker=ticker,
        mapping_status=status,  # type: ignore[arg-type]
        match_id="match-1" if status == "mapped" else None,
        contract_type=contract_type,
        contract_outcome=outcome if status == "mapped" else None,  # type: ignore[arg-type]
    )


def _snapshot(
    at: datetime,
    *,
    yes_ask: Decimal | None = Decimal("0.50"),
    yes_bid: Decimal | None = Decimal("0.48"),
    ticker: str = "KXATPMATCH-26JUL19ABCD-A",
) -> MarketSnapshot:
    return MarketSnapshot(
        market_ticker=ticker,
        period_start_at=at,
        period_end_at=at,
        interval_minutes=0,
        yes_bid_close=None,
        yes_ask_close=None,
        price_open=None,
        price_high=None,
        price_low=None,
        price_close=None,
        price_mean=None,
        volume=Decimal("0"),
        open_interest=Decimal("0"),
        raw_payload={},
        match_id="match-1",
        yes_bid=yes_bid,
        yes_ask=yes_ask,
    )


def test_hand_computed_edge_player_a() -> None:
    # ask 0.50 + fee 0.02 = break-even 0.52; model 0.60 → edge 0.08
    assert kalshi_taker_fee(Decimal("0.50")) == Decimal("0.02")
    assert break_even_yes_probability(Decimal("0.50")) == Decimal("0.52")
    edge = compute_edge(
        prediction=_prediction(),
        mapping=_mapping("player_a"),
        snapshot=_snapshot(T1),
        uncertainty=0.02,
    )
    assert edge.model_probability == pytest.approx(0.60)
    assert edge.break_even_probability == Decimal("0.52")
    assert edge.edge == pytest.approx(0.08)
    assert edge.conservative_edge == pytest.approx(0.06)
    assert edge.contract_outcome == "player_a"
    assert edge.observed_at < edge.kickoff_at


def test_player_b_uses_complement_probability() -> None:
    edge = compute_edge(
        prediction=_prediction(p_a=0.60),
        mapping=_mapping("player_b", ticker="KXATPMATCH-26JUL19ABCD-B"),
        snapshot=_snapshot(T1, ticker="KXATPMATCH-26JUL19ABCD-B"),
        uncertainty=0.0,
    )
    assert edge.model_probability == pytest.approx(0.40)
    assert edge.contract_outcome == "player_b"


@pytest.mark.parametrize(
    "mapping",
    [
        _mapping(status="unmapped"),
        _mapping(status="ambiguous"),
        _mapping("player_a", contract_type="set_betting"),
        TennisMarketMatchMapping(
            market_ticker="x",
            mapping_status="mapped",
            match_id="match-1",
            contract_type="match_winner",
            contract_outcome=None,
        ),
    ],
)
def test_reject_bad_mappings(mapping: TennisMarketMatchMapping) -> None:
    with pytest.raises(EdgeComputationError):
        require_binary_mapping(mapping)


def test_prediction_after_snapshot_rejected() -> None:
    with pytest.raises(EdgeComputationError, match="predicted_at"):
        compute_edge(
            prediction=_prediction(predicted_at=T2),
            mapping=_mapping(),
            snapshot=_snapshot(T1),
            uncertainty=0.02,
        )


def test_repository_persists_tennis_tables_only() -> None:
    client = FakeTennisSupabaseClient()
    repo = TennisSignalRepository(client)
    prediction = _prediction()
    repo.upsert_prediction(prediction)
    edge = compute_edge(
        prediction=prediction,
        mapping=_mapping(),
        snapshot=_snapshot(T1),
        uncertainty=0.02,
    )
    repo.append_edge(edge)
    assert len(client.tables["tennis_predictions"]) == 1
    assert len(client.tables["tennis_edge_observations"]) == 1
    assert client.tables["predictions"] == []
    assert client.tables["edge_observations"] == []
