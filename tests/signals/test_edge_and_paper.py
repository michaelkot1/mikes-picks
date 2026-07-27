"""M5 edge, entry/exit, and paper-ledger tests with hand-computed checks."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from features.builder import MatchRecord
from markets.implied import break_even_yes_probability, kalshi_taker_fee
from markets.models import MarketMatchMapping, MarketSnapshot
from signals.edge import (
    EdgeComputationError,
    compute_edge,
    require_1x2_mapping,
    select_executable_yes_quote,
)
from signals.entry import EntryPolicy
from signals.exit import ExitPolicy, exit_pnl, settlement_pnl
from signals.models import Prediction
from signals.paper import PaperConfig, PaperSimulator, ask_depth
from signals.report import build_paper_report
from signals.repository import SignalRepository
from signals.uncertainty import UncertaintyPolicy, uncertainty_for_outcome

from fake_supabase import FakeSupabaseClient

UTC = timezone.utc
KICKOFF = datetime(2025, 7, 19, 19, 30, tzinfo=UTC)
T0 = datetime(2025, 7, 19, 12, 0, tzinfo=UTC)
T1 = datetime(2025, 7, 19, 15, 0, tzinfo=UTC)
T2 = datetime(2025, 7, 19, 18, 0, tzinfo=UTC)


def _prediction(
    *,
    p_home: float = 0.60,
    p_draw: float = 0.25,
    p_away: float = 0.15,
    predicted_at: datetime = T0,
) -> Prediction:
    return Prediction(
        match_id="match-1",
        model_version="test-model-v1",
        predicted_at=predicted_at,
        kickoff_at=KICKOFF,
        p_home=p_home,
        p_draw=p_draw,
        p_away=p_away,
        fold_key="fold-1",
        fold_index=1,
    )


def _mapping(
    outcome: str = "home",
    *,
    status: str = "mapped",
    contract_type: str = "team_win",
    ticker: str = "KXMLSGAME-25JUL19SEAPOR-SEA",
) -> MarketMatchMapping:
    return MarketMatchMapping(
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
    order_book_summary: dict | None = None,
    ticker: str = "KXMLSGAME-25JUL19SEAPOR-SEA",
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
        order_book_summary=order_book_summary,
    )


def test_hand_computed_edge_home_contract() -> None:
    # ask 0.50 + fee 0.02 = break-even 0.52; model 0.60 → edge 0.08
    # uncertainty 0.02 → lower 0.58 → conservative 0.06
    assert kalshi_taker_fee(Decimal("0.50")) == Decimal("0.02")
    assert break_even_yes_probability(Decimal("0.50")) == Decimal("0.52")
    edge = compute_edge(
        prediction=_prediction(),
        mapping=_mapping("home"),
        snapshot=_snapshot(T1),
        uncertainty=0.02,
    )
    assert edge.model_probability == pytest.approx(0.60)
    assert edge.break_even_probability == Decimal("0.52")
    assert edge.edge == pytest.approx(0.08)
    assert edge.conservative_edge == pytest.approx(0.06)
    assert edge.quote_side == "yes_ask"
    assert edge.observed_at < edge.kickoff_at


def test_draw_and_away_use_matching_probability_slot() -> None:
    draw = compute_edge(
        prediction=_prediction(),
        mapping=_mapping("draw", contract_type="draw", ticker="…-TIE"),
        snapshot=_snapshot(T1, ticker="…-TIE"),
        uncertainty=0.0,
    )
    away = compute_edge(
        prediction=_prediction(),
        mapping=_mapping("away", ticker="…-POR"),
        snapshot=_snapshot(T1, ticker="…-POR"),
        uncertainty=0.0,
    )
    assert draw.model_probability == pytest.approx(0.25)
    assert away.model_probability == pytest.approx(0.15)


@pytest.mark.parametrize(
    "mapping",
    [
        _mapping(status="unmapped"),
        _mapping(status="ambiguous"),
        _mapping("home", contract_type="total"),
        MarketMatchMapping(
            market_ticker="x",
            mapping_status="mapped",
            match_id="match-1",
            contract_type="team_win",
            contract_outcome=None,
        ),
    ],
)
def test_reject_unmapped_ambiguous_non_1x2_and_missing_outcome(
    mapping: MarketMatchMapping,
) -> None:
    with pytest.raises(EdgeComputationError):
        require_1x2_mapping(mapping)


def test_prediction_and_snapshot_must_be_before_kickoff() -> None:
    with pytest.raises(ValueError, match="predicted_at"):
        Prediction(
            match_id="m",
            model_version="v",
            predicted_at=KICKOFF,
            kickoff_at=KICKOFF,
            p_home=0.4,
            p_draw=0.3,
            p_away=0.3,
        )
    with pytest.raises(EdgeComputationError, match="before kickoff"):
        compute_edge(
            prediction=_prediction(),
            mapping=_mapping(),
            snapshot=_snapshot(KICKOFF),
            uncertainty=0.02,
        )


def test_prediction_after_snapshot_rejected_as_leakage() -> None:
    with pytest.raises(EdgeComputationError, match="predicted_at"):
        compute_edge(
            prediction=_prediction(predicted_at=T2),
            mapping=_mapping(),
            snapshot=_snapshot(T1),
            uncertainty=0.02,
        )


def test_uncertainty_uses_only_earlier_folds() -> None:
    policy = UncertaintyPolicy(margin=0.01, use_empirical_mae=True)
    earlier = [((0.9, 0.05, 0.05), 0), ((0.8, 0.1, 0.1), 2)]
    # MAE on home: |0.9-1| + |0.8-0| = 0.1 + 0.8 = 0.45
    u = uncertainty_for_outcome(
        policy=policy, outcome_index=0, earlier_predictions=earlier
    )
    assert u == pytest.approx(0.45)
    # Empty earlier → configured margin only.
    assert uncertainty_for_outcome(
        policy=policy, outcome_index=0, earlier_predictions=[]
    ) == pytest.approx(0.01)


def test_entry_requires_conservative_edge_threshold() -> None:
    policy = EntryPolicy(min_edge=0.05, uncertainty_margin=0.02)
    edge = compute_edge(
        prediction=_prediction(),
        mapping=_mapping(),
        snapshot=_snapshot(T1),
        uncertainty=0.02,
    )
    # conservative = 0.60 - 0.02 - 0.52 = 0.06 >= 0.05
    assert policy.evaluate(edge).should_enter is True
    strict = EntryPolicy(min_edge=0.07, uncertainty_margin=0.02)
    assert strict.evaluate(edge).should_enter is False


def test_force_hold_disables_early_exits() -> None:
    from signals.models import PositionState

    position = PositionState(
        trade_key="t-hold",
        match_id="match-1",
        market_ticker="KXMLSGAME-25JUL19SEAPOR-SEA",
        contract_outcome="home",
        model_version="test-model-v1",
        contracts=1,
        entry_observed_at=T0,
        entry_price=Decimal("0.50"),
        entry_fee=Decimal("0.02"),
        entry_break_even=Decimal("0.52"),
        entry_model_probability=0.60,
        entry_conservative_edge=0.06,
        kickoff_at=KICKOFF,
    )
    policy = ExitPolicy(
        exit_edge_floor=0.0,
        profit_lock_dollars=0.05,
        uncertainty_margin=0.02,
        force_hold=True,
    )
    snap = _snapshot(T1, yes_ask=Decimal("0.55"), yes_bid=Decimal("0.60"))
    signal = policy.evaluate(position, snapshot=snap, model_probability=0.60)
    assert signal.should_exit is False


def test_exit_at_bid_with_both_fees_profit_lock_and_evaporated() -> None:
    position_kickoff = KICKOFF
    from signals.models import PositionState

    position = PositionState(
        trade_key="t1",
        match_id="match-1",
        market_ticker="KXMLSGAME-25JUL19SEAPOR-SEA",
        contract_outcome="home",
        model_version="test-model-v1",
        contracts=1,
        entry_observed_at=T0,
        entry_price=Decimal("0.50"),
        entry_fee=Decimal("0.02"),
        entry_break_even=Decimal("0.52"),
        entry_model_probability=0.60,
        entry_conservative_edge=0.06,
        kickoff_at=position_kickoff,
    )
    policy = ExitPolicy(
        exit_edge_floor=0.0,
        profit_lock_dollars=0.05,
        uncertainty_margin=0.02,
    )
    # Entry cost 0.52; bid 0.60 fee ceil(0.07*0.6*0.4=0.0168)=0.02 → net 0.58
    # unrealized = 0.58 - 0.52 = 0.06 >= 0.05 → profit_lock
    snap = _snapshot(T1, yes_ask=Decimal("0.55"), yes_bid=Decimal("0.60"))
    signal = policy.evaluate(position, snapshot=snap, model_probability=0.60)
    assert signal.should_exit is True
    assert signal.reason == "profit_lock"
    assert signal.liquidation_price == Decimal("0.60")
    assert signal.exit_fee == Decimal("0.02")

    # Edge evaporated: model drops so conservative edge <= 0.
    snap2 = _snapshot(T1, yes_ask=Decimal("0.55"), yes_bid=Decimal("0.50"))
    signal2 = policy.evaluate(position, snapshot=snap2, model_probability=0.50)
    # lower=0.48, break-even=0.55+0.02=0.57, conservative=-0.09
    assert signal2.should_exit is True
    assert signal2.reason == "edge_evaporated"

    # Post-kickoff: never exit.
    post = _snapshot(KICKOFF + timedelta(minutes=1), yes_bid=Decimal("0.90"))
    signal3 = policy.evaluate(
        position, snapshot=post, model_probability=0.9, now=post.observed_at
    )
    assert signal3.should_exit is False


def test_settlement_and_exit_pnl_hand_computed() -> None:
    # Win: payout 1 - cost 0.52 = 0.48
    assert settlement_pnl(
        contracts=1,
        entry_price=Decimal("0.50"),
        entry_fee=Decimal("0.02"),
        won=True,
    ) == Decimal("0.48")
    assert settlement_pnl(
        contracts=1,
        entry_price=Decimal("0.50"),
        entry_fee=Decimal("0.02"),
        won=False,
    ) == Decimal("-0.52")
    # Exit at 0.60 - 0.02 fee - 0.52 entry = 0.06
    assert exit_pnl(
        contracts=1,
        entry_price=Decimal("0.50"),
        entry_fee=Decimal("0.02"),
        exit_price=Decimal("0.60"),
        exit_fee=Decimal("0.02"),
    ) == Decimal("0.06")


def test_paper_rejects_missing_quote_and_insufficient_depth() -> None:
    config = PaperConfig(
        contracts_per_trade=1,
        min_ask_depth=5,
        entry=EntryPolicy(min_edge=0.01, uncertainty_margin=0.0),
        exit=ExitPolicy(
            exit_edge_floor=0.0, profit_lock_dollars=1.0, uncertainty_margin=0.0
        ),
    )
    sim = PaperSimulator(config)
    mapping = _mapping()
    match = MatchRecord(
        id="match-1",
        season=2025,
        kickoff_at=KICKOFF,
        home_team_id="sea",
        away_team_id="por",
        status="FT",
        home_score=2,
        away_score=0,
    )
    # Missing ask → no edge / no entry; depth rejection path via direct fill helper.
    thin = _snapshot(T1, yes_ask=Decimal("0.40"), order_book_summary={"yes_ask_depth": 1})
    assert ask_depth(thin) == 1
    fill = sim._try_entry_fill(
        trade_key="t-thin",
        snapshot=thin,
        edge=compute_edge(
            prediction=_prediction(p_home=0.80, p_draw=0.10, p_away=0.10),
            mapping=mapping,
            snapshot=thin,
            uncertainty=0.0,
        ),
    )
    assert fill.accepted is False
    assert fill.rejection_reason == "insufficient_depth"

    missing = _snapshot(T1, yes_ask=None, yes_bid=None)
    assert select_executable_yes_quote(missing) is None


def test_paper_settlement_pnl_and_hold_benchmark() -> None:
    config = PaperConfig(
        contracts_per_trade=1,
        min_ask_depth=1,
        entry=EntryPolicy(min_edge=0.03, uncertainty_margin=0.0),
        exit=ExitPolicy(
            exit_edge_floor=-1.0,  # never evaporate
            profit_lock_dollars=10.0,  # never profit-lock
            uncertainty_margin=0.0,
        ),
    )
    mapping = _mapping()
    match = MatchRecord(
        id="match-1",
        season=2025,
        kickoff_at=KICKOFF,
        home_team_id="sea",
        away_team_id="por",
        status="FT",
        home_score=1,
        away_score=0,
    )
    # Model 0.70 vs break-even 0.52 → enter; hold to settlement home win.
    result = PaperSimulator(config).run(
        predictions=[_prediction(p_home=0.70, p_draw=0.20, p_away=0.10)],
        mappings=[mapping],
        snapshots_by_ticker={
            mapping.market_ticker: [_snapshot(T1, yes_ask=Decimal("0.50"))]
        },
        matches_by_id={match.id: match},
    )
    accepted = [p for p in result.positions if p.status == "settled"]
    assert len(accepted) == 1
    assert accepted[0].realized_pnl == Decimal("0.48")
    assert accepted[0].held_to_settlement_pnl == Decimal("0.48")
    report = build_paper_report(result)
    assert report.net_pnl == pytest.approx(0.48)
    assert report.trades == 1


def test_paper_ledger_append_only_idempotent() -> None:
    client = FakeSupabaseClient()
    repo = SignalRepository(client)
    from signals.models import PositionState, PaperFill

    pos = PositionState(
        trade_key="paper-1",
        match_id="match-1",
        market_ticker="T",
        contract_outcome="home",
        model_version="v1",
        contracts=1,
        entry_observed_at=T0,
        entry_price=Decimal("0.50"),
        entry_fee=Decimal("0.02"),
        entry_break_even=Decimal("0.52"),
        entry_model_probability=0.6,
        entry_conservative_edge=0.06,
        kickoff_at=KICKOFF,
        status="settled",
        realized_pnl=Decimal("0.48"),
        held_to_settlement_pnl=Decimal("0.48"),
    )
    fill = PaperFill(
        trade_key="paper-1",
        fill_key="paper-1-entry",
        fill_role="entry",
        observed_at=T0,
        price=Decimal("0.50"),
        fee=Decimal("0.02"),
        contracts=1,
        accepted=True,
    )
    repo.append_paper_result([pos], [fill])
    repo.append_paper_result([pos], [fill])
    assert len(client.tables["paper_trades"]) == 1
    assert len(client.tables["paper_fills"]) == 1


def test_cli_redacts_and_declares_no_live_orders(
    capsys: pytest.CaptureFixture[str],
) -> None:
    from signals.cli import main

    client = FakeSupabaseClient()
    code = main(
        ["paper", "--model-version", "missing-v1", "--report"],
        client=client,
    )
    assert code == 0
    payload = __import__("json").loads(capsys.readouterr().out)
    assert payload["live_orders"] is False
    assert "create_order" in payload["forbidden_order_endpoints"]
    assert "owner_blockers" in payload
