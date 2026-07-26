"""M6 predict export + decision board unit tests."""

from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from pathlib import Path

import pytest

from features.builder import MatchRecord
from markets.models import MarketMatchMapping, MarketSnapshot
from signals.cli import build_parser, main
from signals.edge import compute_board_edge, latest_prekickoff_snapshot
from signals.entry import EntryPolicy
from signals.models import Prediction
from signals.predict import (
    fit_and_score,
    fit_and_score_walk_forward,
    select_upcoming,
)
from signals.report import BoardRow, format_board_table, write_board_csv
from signals.repository import SignalRepository

from fake_supabase import FakeSupabaseClient

UTC = timezone.utc
AS_OF = datetime(2026, 7, 20, 12, 0, tzinfo=UTC)


def _finished(index: int, *, home: int = 1, away: int = 0) -> MatchRecord:
    return MatchRecord(
        id=f"fin-{index:03d}",
        season=2025,
        kickoff_at=datetime(2025, 3, 1, 20, tzinfo=UTC) + timedelta(days=index),
        home_team_id="A" if index % 2 == 0 else "B",
        away_team_id="B" if index % 2 == 0 else "A",
        status="finished",
        home_score=home,
        away_score=away,
    )


def _upcoming(index: int, *, days_ahead: int = 1) -> MatchRecord:
    return MatchRecord(
        id=f"up-{index:03d}",
        season=2026,
        kickoff_at=AS_OF + timedelta(days=days_ahead, hours=index),
        home_team_id="A",
        away_team_id="B",
        status="notstarted",
        home_score=None,
        away_score=None,
    )


def test_select_upcoming_excludes_finished_and_past_kickoff() -> None:
    past_unfinished = MatchRecord(
        id="past",
        season=2026,
        kickoff_at=AS_OF - timedelta(hours=1),
        home_team_id="A",
        away_team_id="B",
        status="notstarted",
    )
    matches = [_finished(0), past_unfinished, _upcoming(0)]
    selected = select_upcoming(matches, as_of=AS_OF)
    assert [m.id for m in selected] == ["up-000"]


def test_fit_and_score_no_leakage_and_upsert() -> None:
    finished = [
        _finished(i, home=1 if i % 3 else 0, away=0 if i % 3 else 1)
        for i in range(40)
    ]
    upcoming = [_upcoming(0), _upcoming(1, days_ahead=2)]
    result = fit_and_score(
        finished + upcoming,
        model_name="poisson",
        as_of=AS_OF,
        calibrate=False,
        uncertainty_margin=0.02,
    )
    assert result.finished_train == 40
    assert result.upcoming_scored == 2
    assert result.model_version == "poisson-independent-v1"
    assert all(p.predicted_at < p.kickoff_at for p in result.predictions)
    assert all(abs(p.p_home + p.p_draw + p.p_away - 1.0) < 1e-6 for p in result.predictions)

    client = FakeSupabaseClient()
    n = SignalRepository(client).upsert_predictions(result.predictions)
    assert n == 2
    assert len(client.tables["predictions"]) == 2


def test_fit_and_score_calibrated_label() -> None:
    finished = [
        _finished(i, home=2 if i % 2 == 0 else 0, away=0 if i % 2 == 0 else 1)
        for i in range(80)
    ]
    result = fit_and_score(
        finished + [_upcoming(0)],
        model_name="elo",
        as_of=AS_OF,
        calibrate=True,
    )
    assert result.upcoming_scored == 1
    # Holdout may or may not yield a calibrator depending on data; version
    # reflects whether calibration actually fit.
    if result.calibrated:
        assert result.model_version.endswith("-calibrated")
    else:
        assert result.model_version == "elo-1x2-v1"


def test_fit_and_score_walk_forward_no_leakage_and_target_filter() -> None:
    finished = [
        _finished(i, home=1 if i % 3 else 0, away=0 if i % 3 else 1)
        for i in range(80)
    ]
    target_ids = {finished[-5].id, finished[-3].id}
    result = fit_and_score_walk_forward(
        finished,
        model_name="poisson",
        target_match_ids=target_ids,
        calibrate=False,
        uncertainty_margin=0.02,
    )
    assert result.targets == "archive"
    assert result.upcoming_scored == 0
    assert result.archive_scored == len(result.predictions)
    assert result.fold_scheme is not None
    assert {p.match_id for p in result.predictions} <= target_ids
    assert all(p.predicted_at < p.kickoff_at for p in result.predictions)
    assert all(p.fold_key is not None for p in result.predictions)
    # Lead time must leave room for archived pre-kickoff quotes (not kickoff-ε).
    assert all(
        (p.kickoff_at - p.predicted_at) > timedelta(hours=1)
        for p in result.predictions
    )
    # Predictions only for later folds that include the target ids.
    assert result.archive_scored >= 1


def test_compute_board_edge_ignores_predicted_at_ordering() -> None:
    kickoff = AS_OF + timedelta(days=1)
    # Prediction "now" after an older quote — historical compute_edge would reject.
    prediction = Prediction(
        match_id="up-000",
        model_version="poisson-independent-v1",
        predicted_at=AS_OF,
        kickoff_at=kickoff,
        p_home=0.55,
        p_draw=0.25,
        p_away=0.20,
        uncertainty_home=0.02,
    )
    mapping = MarketMatchMapping(
        market_ticker="KXMLSGAME-26JUL21AB-A",
        mapping_status="mapped",
        match_id="up-000",
        contract_type="team_win",
        contract_outcome="home",
    )
    older_quote = AS_OF - timedelta(hours=2)
    snapshot = MarketSnapshot(
        market_ticker=mapping.market_ticker,
        period_start_at=older_quote,
        period_end_at=older_quote,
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
        match_id="up-000",
        yes_ask=Decimal("0.40"),
        yes_bid=Decimal("0.38"),
    )
    edge = compute_board_edge(
        prediction=prediction,
        mapping=mapping,
        snapshot=snapshot,
        uncertainty=0.02,
    )
    assert edge.model_probability == 0.55
    assert edge.edge > 0
    signal = EntryPolicy(min_edge=0.03, uncertainty_margin=0.02).evaluate(edge)
    assert signal.should_enter is True


def test_latest_prekickoff_snapshot() -> None:
    kickoff = AS_OF + timedelta(hours=5)
    early = MarketSnapshot(
        market_ticker="T",
        period_start_at=AS_OF - timedelta(hours=3),
        period_end_at=AS_OF - timedelta(hours=3),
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
        yes_ask=Decimal("0.5"),
    )
    late = MarketSnapshot(
        market_ticker="T",
        period_start_at=AS_OF - timedelta(hours=1),
        period_end_at=AS_OF - timedelta(hours=1),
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
        yes_ask=Decimal("0.55"),
    )
    after = MarketSnapshot(
        market_ticker="T",
        period_start_at=kickoff + timedelta(minutes=1),
        period_end_at=kickoff + timedelta(minutes=1),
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
        yes_ask=Decimal("0.9"),
    )
    picked = latest_prekickoff_snapshot([early, after, late], kickoff_at=kickoff)
    assert picked is not None
    assert picked.yes_ask == Decimal("0.55")


def test_board_csv_and_table(tmp_path: Path) -> None:
    rows = [
        BoardRow(
            match_id="m1",
            home_team="Seattle",
            away_team="Portland",
            kickoff_at="2026-07-21T19:00:00+00:00",
            contract_outcome="home",
            market_ticker="TICK-SEA",
            p_home=0.5,
            p_draw=0.25,
            p_away=0.25,
            model_probability=0.5,
            break_even=0.45,
            edge=0.05,
            conservative_edge=0.03,
            decision="BUY",
            reason="conservative_edge=0.0300 >= min_edge=0.0300",
        )
    ]
    path = write_board_csv(rows, tmp_path / "board.csv")
    text = Path(path).read_text(encoding="utf-8")
    assert "BUY" in text and "Seattle" in text
    table = format_board_table(rows)
    assert "BUY" in table and "Seattle" in table


def test_cli_predict_and_board_help() -> None:
    parser = build_parser()
    predict = parser.parse_args(["predict", "--model", "poisson", "--no-calibrate"])
    assert predict.command == "predict"
    assert predict.no_calibrate is True
    assert predict.targets == "upcoming"
    archive = parser.parse_args(
        ["predict", "--targets", "archive", "--mapped-only", "--no-calibrate"]
    )
    assert archive.targets == "archive"
    assert archive.mapped_only is True
    board = parser.parse_args(
        ["board", "--model-version", "poisson-independent-v1"]
    )
    assert board.command == "board"
    assert board.no_table is False
    quiet = parser.parse_args(
        ["board", "--model-version", "poisson-independent-v1", "--no-table"]
    )
    assert quiet.no_table is True


def test_cli_predict_persist_with_fake_client() -> None:
    client = FakeSupabaseClient()
    # Seed finished + upcoming matches.
    for i in range(40):
        kickoff = datetime(2025, 3, 1, 20, tzinfo=UTC) + timedelta(days=i)
        client.tables["matches"].append(
            {
                "id": f"fin-{i:03d}",
                "season": 2025,
                "kickoff_at": kickoff.isoformat().replace("+00:00", "Z"),
                "home_team_id": "A" if i % 2 == 0 else "B",
                "away_team_id": "B" if i % 2 == 0 else "A",
                "status": "finished",
                "home_score": 1 if i % 3 else 0,
                "away_score": 0 if i % 3 else 1,
            }
        )
    # Far-future kickoff so CLI's datetime.now() always treats it as upcoming.
    future = datetime(2099, 8, 1, 19, 0, tzinfo=UTC)
    client.tables["matches"].append(
        {
            "id": "up-001",
            "season": 2099,
            "kickoff_at": future.isoformat().replace("+00:00", "Z"),
            "home_team_id": "A",
            "away_team_id": "B",
            "status": "notstarted",
            "home_score": None,
            "away_score": None,
        }
    )
    code = main(
        ["predict", "--model", "poisson", "--no-calibrate", "--persist"],
        client=client,
    )
    assert code == 0
    assert len(client.tables["predictions"]) >= 1


def test_cli_board_empty_predictions() -> None:
    client = FakeSupabaseClient()
    code = main(
        ["board", "--model-version", "missing-v1", "--no-table"],
        client=client,
    )
    assert code == 0


def test_cli_board_mapped_quote_buy_and_pass(
    capsys: pytest.CaptureFixture[str],
) -> None:
    """Fake-client happy path: mapped ticker + quote → BUY and PASS rows."""
    client = FakeSupabaseClient()
    kickoff = datetime(2099, 8, 1, 19, 0, tzinfo=UTC)
    quote_at = datetime(2099, 8, 1, 17, 0, tzinfo=UTC)
    predicted_at = datetime(2099, 8, 1, 16, 0, tzinfo=UTC)
    match_id = "up-board-001"

    client.tables["matches"].append(
        {
            "id": match_id,
            "season": 2099,
            "kickoff_at": kickoff.isoformat().replace("+00:00", "Z"),
            "home_team_id": "team-a",
            "away_team_id": "team-b",
            "status": "notstarted",
            "home_score": None,
            "away_score": None,
        }
    )
    client.tables["team_aliases"].extend(
        [
            {"team_id": "team-a", "name": "Seattle"},
            {"team_id": "team-b", "name": "Portland"},
        ]
    )
    client.tables["predictions"].append(
        {
            "id": "pred-1",
            "match_id": match_id,
            "model_version": "poisson-independent-v1",
            "predicted_at": predicted_at.isoformat().replace("+00:00", "Z"),
            "kickoff_at": kickoff.isoformat().replace("+00:00", "Z"),
            "p_home": 0.55,
            "p_draw": 0.25,
            "p_away": 0.20,
            "uncertainty_home": 0.02,
            "uncertainty_draw": 0.02,
            "uncertainty_away": 0.02,
            "feature_set_version": "pregame-v1",
            "source_run_key": "test",
        }
    )
    # Cheap home ask → BUY; expensive away ask → PASS (EntryPolicy defaults).
    client.tables["market_match_mappings"].extend(
        [
            {
                "market_ticker": "TICK-HOME",
                "mapping_status": "mapped",
                "match_id": match_id,
                "contract_type": "team_win",
                "contract_outcome": "home",
                "candidate_match_ids": [],
            },
            {
                "market_ticker": "TICK-AWAY",
                "mapping_status": "mapped",
                "match_id": match_id,
                "contract_type": "team_win",
                "contract_outcome": "away",
                "candidate_match_ids": [],
            },
        ]
    )
    for ticker, ask in (("TICK-HOME", "0.40"), ("TICK-AWAY", "0.70")):
        client.tables["market_snapshots"].append(
            {
                "market_ticker": ticker,
                "period_start_at": quote_at.isoformat().replace("+00:00", "Z"),
                "period_end_at": quote_at.isoformat().replace("+00:00", "Z"),
                "interval_minutes": 0,
                "yes_ask": ask,
                "yes_bid": "0.38",
                "volume": "0",
                "open_interest": "0",
                "match_id": match_id,
                "raw_payload": {},
            }
        )

    code = main(
        ["board", "--model-version", "poisson-independent-v1"],
        client=client,
    )
    assert code == 0
    captured = capsys.readouterr()
    assert "BUY" in captured.err
    assert "PASS" in captured.err
    assert "Seattle" in captured.err
    payload = json.loads(captured.out)
    assert payload["live_orders"] is False
    assert payload["buy_count"] == 1
    assert payload["pass_count"] == 1
    decisions = {row["contract_outcome"]: row["decision"] for row in payload["board"]}
    assert decisions["home"] == "BUY"
    assert decisions["away"] == "PASS"
    assert "table" not in payload  # printed to stderr, popped from JSON
