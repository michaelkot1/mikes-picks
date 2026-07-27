"""M7-R1 entry-timing window filter tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from features.builder import MatchRecord
from markets.models import MarketMatchMapping, MarketSnapshot
from signals.entry import EntryPolicy
from signals.exit import ExitPolicy
from signals.models import Prediction
from signals.paper import PaperConfig, PaperSimulator
from signals.timing import EntryTimingPolicy

UTC = timezone.utc
KICKOFF = datetime(2025, 7, 19, 19, 30, tzinfo=UTC)


def _prediction() -> Prediction:
    return Prediction(
        match_id="match-1",
        model_version="v1",
        predicted_at=KICKOFF - timedelta(hours=48),
        kickoff_at=KICKOFF,
        p_home=0.70,
        p_draw=0.20,
        p_away=0.10,
    )


def _mapping() -> MarketMatchMapping:
    return MarketMatchMapping(
        market_ticker="KXMLSGAME-25JUL19SEAPOR-SEA",
        mapping_status="mapped",
        match_id="match-1",
        contract_type="team_win",
        contract_outcome="home",
    )


def _snap(hours_before: float, *, ask: str = "0.50") -> MarketSnapshot:
    at = KICKOFF - timedelta(hours=hours_before)
    return MarketSnapshot(
        market_ticker="KXMLSGAME-25JUL19SEAPOR-SEA",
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
        yes_bid=Decimal("0.48"),
        yes_ask=Decimal(ask),
    )


def _match() -> MatchRecord:
    return MatchRecord(
        id="match-1",
        season=2025,
        kickoff_at=KICKOFF,
        home_team_id="sea",
        away_team_id="por",
        status="FT",
        home_score=1,
        away_score=0,
    )


def _run(timing: EntryTimingPolicy, snaps: list[MarketSnapshot]):
    config = PaperConfig(
        contracts_per_trade=1,
        min_ask_depth=1,
        entry=EntryPolicy(min_edge=0.03, uncertainty_margin=0.0),
        exit=ExitPolicy(
            exit_edge_floor=-1.0,
            profit_lock_dollars=10.0,
            uncertainty_margin=0.0,
            force_hold=True,
        ),
        timing=timing,
    )
    return PaperSimulator(config).run(
        predictions=[_prediction()],
        mappings=[_mapping()],
        snapshots_by_ticker={_mapping().market_ticker: snaps},
        matches_by_id={"match-1": _match()},
    )


def test_within_hour_bounds() -> None:
    policy = EntryTimingPolicy(
        mode="first_signal", min_hours_to_kickoff=1.0, max_hours_to_kickoff=12.0
    )
    mid = KICKOFF - timedelta(hours=6)
    assert policy.within_hour_bounds(observed_at=mid, kickoff_at=KICKOFF)
    assert not policy.within_hour_bounds(
        observed_at=KICKOFF - timedelta(hours=0.5), kickoff_at=KICKOFF
    )
    assert not policy.within_hour_bounds(
        observed_at=KICKOFF - timedelta(hours=24), kickoff_at=KICKOFF
    )


def test_window_mode_requires_bounds() -> None:
    with pytest.raises(ValueError, match="window mode"):
        EntryTimingPolicy(mode="window", min_hours_to_kickoff=1.0)


def test_first_signal_outside_window_skipped() -> None:
    # Edge clears at 36h and at 3h; window 0–24h should enter at 3h only.
    result = _run(
        EntryTimingPolicy(
            mode="first_signal", min_hours_to_kickoff=0.0, max_hours_to_kickoff=24.0
        ),
        [_snap(36), _snap(3)],
    )
    accepted = [p for p in result.positions if p.status in {"settled", "exited"}]
    assert len(accepted) == 1
    assert accepted[0].entry_observed_at == KICKOFF - timedelta(hours=3)


def test_always_late_uses_last_snapshot_only() -> None:
    result = _run(
        EntryTimingPolicy(mode="always_late"),
        [_snap(36), _snap(12), _snap(2)],
    )
    accepted = [p for p in result.positions if p.status in {"settled", "exited"}]
    assert len(accepted) == 1
    assert accepted[0].entry_observed_at == KICKOFF - timedelta(hours=2)


def test_first_signal_unbounded_enters_earliest() -> None:
    result = _run(
        EntryTimingPolicy(mode="first_signal"),
        [_snap(36), _snap(12)],
    )
    accepted = [p for p in result.positions if p.status in {"settled", "exited"}]
    assert len(accepted) == 1
    assert accepted[0].entry_observed_at == KICKOFF - timedelta(hours=36)
