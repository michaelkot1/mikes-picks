"""T5-2 chronological paper replay on a frozen fixture window."""

from __future__ import annotations

from datetime import datetime, timezone
from decimal import Decimal

import pytest

from markets.models import MarketSnapshot
from tennis.features.builder import TennisMatchRecord
from tennis.markets.models import TennisMarketMatchMapping
from tennis.signals.edge import compute_edge
from tennis.signals.entry import EntryPolicy
from tennis.signals.exit import ExitPolicy, settlement_pnl
from tennis.signals.models import Prediction
from tennis.signals.paper import PaperConfig, PaperSimulator, ask_depth
from tennis.signals.predict import prediction_from_record
from tennis.signals.report import build_paper_report, empty_paper_report
from tennis.signals.repository import TennisSignalRepository
from tennis.backtest.harness import PredictionRecord

from fake_supabase import FakeTennisSupabaseClient

# Deliberate historical fixture window (not live today-only ops path).
# Freeze date for docs/replay: 2026-07-19 UTC.
UTC = timezone.utc
KICKOFF = datetime(2026, 7, 19, 19, 30, tzinfo=UTC)
T0 = datetime(2026, 7, 19, 12, 0, tzinfo=UTC)
T1 = datetime(2026, 7, 19, 15, 0, tzinfo=UTC)
REPLAY_FREEZE_DATE = "2026-07-19"


def _prediction(*, p_a: float = 0.70) -> Prediction:
    return Prediction(
        match_id="match-1",
        model_version="tennis-elo-career-v1",
        predicted_at=T0,
        kickoff_at=KICKOFF,
        p_player_a=p_a,
        p_player_b=1.0 - p_a,
    )


def _mapping(
    outcome: str = "player_a",
    ticker: str = "KXATPMATCH-26JUL19ABCD-A",
) -> TennisMarketMatchMapping:
    return TennisMarketMatchMapping(
        market_ticker=ticker,
        mapping_status="mapped",
        match_id="match-1",
        contract_type="match_winner",
        contract_outcome=outcome,  # type: ignore[arg-type]
    )


def _snapshot(
    at: datetime,
    *,
    yes_ask: Decimal = Decimal("0.40"),
    yes_bid: Decimal = Decimal("0.38"),
    ticker: str = "KXATPMATCH-26JUL19ABCD-A",
    depth: int | None = 10,
) -> MarketSnapshot:
    summary = {"yes_ask_depth": depth} if depth is not None else None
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
        order_book_summary=summary,
    )


def _match(*, winner: str = "player-a") -> TennisMatchRecord:
    return TennisMatchRecord(
        id="match-1",
        season=2026,
        scheduled_start_at=KICKOFF,
        player_a_id="player-a",
        player_b_id="player-b",
        status="finished",
        winner_player_id=winner,
    )


def test_paper_replay_settles_winning_player_a() -> None:
    config = PaperConfig(
        contracts_per_trade=1,
        min_ask_depth=1,
        entry=EntryPolicy(min_edge=0.03, uncertainty_margin=0.02),
        exit=ExitPolicy(
            exit_edge_floor=0.0,
            profit_lock_dollars=1.0,  # force hold to settlement
            uncertainty_margin=0.02,
            force_hold=True,
        ),
    )
    sim = PaperSimulator(config)
    mapping = _mapping()
    result = sim.run(
        predictions=[_prediction(p_a=0.70)],
        mappings=[mapping],
        snapshots_by_ticker={mapping.market_ticker: [_snapshot(T1)]},
        matches_by_id={"match-1": _match(winner="player-a")},
    )
    assert result.entry_signals_fired == 1
    settled = [p for p in result.positions if p.status == "settled"]
    assert len(settled) == 1
    # ask 0.40 fee 0.02 → cost 0.42; win payout 1 → pnl 0.58
    assert settled[0].realized_pnl == settlement_pnl(
        contracts=1,
        entry_price=Decimal("0.40"),
        entry_fee=Decimal("0.02"),
        won=True,
    )
    report = build_paper_report(result)
    assert report.trades == 1
    assert report.net_pnl == pytest.approx(0.58)
    assert REPLAY_FREEZE_DATE == "2026-07-19"


def test_paper_rejects_insufficient_depth() -> None:
    config = PaperConfig(
        contracts_per_trade=1,
        min_ask_depth=5,
        entry=EntryPolicy(min_edge=0.01, uncertainty_margin=0.0),
        exit=ExitPolicy(
            exit_edge_floor=0.0, profit_lock_dollars=1.0, uncertainty_margin=0.0
        ),
    )
    sim = PaperSimulator(config)
    thin = _snapshot(T1, depth=1)
    assert ask_depth(thin) == 1
    edge = compute_edge(
        prediction=_prediction(p_a=0.80),
        mapping=_mapping(),
        snapshot=thin,
        uncertainty=0.0,
    )
    fill = sim._try_entry_fill(trade_key="t-thin", snapshot=thin, edge=edge)
    assert fill.accepted is False
    assert fill.rejection_reason == "insufficient_depth"


def test_prediction_adapter_as_of_before_start() -> None:
    record = PredictionRecord(
        fold_key="fold-1",
        fold_index=0,
        season=2026,
        match_id="match-1",
        scheduled_start_at=KICKOFF,
        prob_a=0.55,
        outcome_a=1,
    )
    pred = prediction_from_record(record, model_version="tennis-elo-career-v1")
    assert pred.predicted_at < pred.kickoff_at
    assert pred.p_player_a == pytest.approx(0.55)
    assert pred.p_player_b == pytest.approx(0.45)


def test_empty_and_nonempty_report() -> None:
    empty = empty_paper_report()
    assert empty.trades == 0
    assert empty.net_pnl == 0.0

    config = PaperConfig(
        contracts_per_trade=1,
        min_ask_depth=1,
        entry=EntryPolicy(min_edge=0.01, uncertainty_margin=0.0),
        exit=ExitPolicy(
            exit_edge_floor=0.0,
            profit_lock_dollars=1.0,
            uncertainty_margin=0.0,
            force_hold=True,
        ),
    )
    result = PaperSimulator(config).run(
        predictions=[_prediction(p_a=0.80)],
        mappings=[_mapping()],
        snapshots_by_ticker={"KXATPMATCH-26JUL19ABCD-A": [_snapshot(T1)]},
        matches_by_id={"match-1": _match()},
    )
    report = build_paper_report(result)
    assert report.trades == 1
    assert "Paper path only" in report.notes[0]


def test_paper_persist_tennis_tables_only() -> None:
    client = FakeTennisSupabaseClient()
    repo = TennisSignalRepository(client)
    config = PaperConfig(
        contracts_per_trade=1,
        min_ask_depth=1,
        entry=EntryPolicy(min_edge=0.01, uncertainty_margin=0.0),
        exit=ExitPolicy(
            exit_edge_floor=0.0,
            profit_lock_dollars=1.0,
            uncertainty_margin=0.0,
            force_hold=True,
        ),
    )
    result = PaperSimulator(config).run(
        predictions=[_prediction(p_a=0.80)],
        mappings=[_mapping()],
        snapshots_by_ticker={"KXATPMATCH-26JUL19ABCD-A": [_snapshot(T1)]},
        matches_by_id={"match-1": _match()},
    )
    repo.append_paper_result(result.positions, result.fills)
    assert client.tables["tennis_paper_trades"]
    assert client.tables["tennis_paper_fills"]
    assert client.tables["paper_trades"] == []
    assert client.tables["paper_fills"] == []
