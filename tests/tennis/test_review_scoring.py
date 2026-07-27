"""Unit tests for T8-5 prediction review scoring (all predictions vs outcomes)."""

from __future__ import annotations

from datetime import datetime, timezone
from math import log

from tennis.signals.review import (
    score_prediction_rows,
    summarize_scored,
)


UTC = timezone.utc
KICKOFF = datetime(2026, 7, 27, 18, 0, tzinfo=UTC)
PRED_AT = datetime(2026, 7, 27, 12, 0, tzinfo=UTC)


def _pred(
    match_id: str,
    *,
    p_a: float = 0.7,
    kickoff: datetime = KICKOFF,
    model_version: str = "tennis-elo-career-v1",
) -> dict:
    return {
        "match_id": match_id,
        "model_version": model_version,
        "predicted_at": PRED_AT.isoformat().replace("+00:00", "Z"),
        "kickoff_at": kickoff.isoformat().replace("+00:00", "Z"),
        "p_player_a": p_a,
        "p_player_b": 1.0 - p_a,
    }


def _match(
    match_id: str,
    *,
    winner: str = "pa",
    player_a: str = "pa",
    player_b: str = "pb",
    status: str = "finished",
) -> dict:
    return {
        "id": match_id,
        "status": status,
        "player_a_id": player_a,
        "player_b_id": player_b,
        "winner_player_id": winner,
    }


def test_score_predictions_brier_and_log_loss() -> None:
    preds = [_pred("m1", p_a=0.8), _pred("m2", p_a=0.3)]
    matches = [
        _match("m1", winner="pa"),  # outcome_a=1
        _match("m2", winner="pb"),  # outcome_a=0
    ]
    scored, summary = score_prediction_rows(preds, matches)
    assert summary.n_scored == 2
    assert summary.n_skipped_unfinished == 0
    assert summary.model_brier is not None
    expected_brier = ((0.8 - 1.0) ** 2 + (0.3 - 0.0) ** 2) / 2
    assert abs(summary.model_brier - expected_brier) < 1e-12
    expected_ll = (-log(0.8) + -log(0.7)) / 2
    assert abs((summary.model_log_loss or 0) - expected_ll) < 1e-12


def test_score_vs_market_mid_delta() -> None:
    preds = [_pred("m1", p_a=0.9)]
    matches = [_match("m1", winner="pa")]
    scored, summary = score_prediction_rows(
        preds,
        matches,
        market_mid_by_match={"m1": 0.6},
    )
    assert summary.n_with_market_mid == 1
    assert summary.market_brier is not None
    assert summary.model_minus_market_brier is not None
    # Model closer to 1 than market 0.6 → negative delta (model better).
    assert summary.model_minus_market_brier < 0
    assert scored[0].market_mid_a == 0.6


def test_day_filter_and_unfinished_skip() -> None:
    other_day = datetime(2026, 7, 26, 18, 0, tzinfo=UTC)
    early_pred = datetime(2026, 7, 26, 10, 0, tzinfo=UTC)
    preds = [
        _pred("m1"),
        {
            **_pred("m2", kickoff=other_day),
            "predicted_at": early_pred.isoformat().replace("+00:00", "Z"),
        },
        _pred("m3"),
    ]
    matches = [
        _match("m1"),
        _match("m2"),
        {"id": "m3", "status": "scheduled", "player_a_id": "pa", "player_b_id": "pb"},
    ]
    scored, summary = score_prediction_rows(
        preds,
        matches,
        day=KICKOFF.date(),
    )
    assert summary.n_predictions == 2  # m1 + m3 on that day
    assert summary.n_scored == 1
    assert summary.n_skipped_unfinished == 1
    assert scored[0].match_id == "m1"


def test_model_version_filter() -> None:
    preds = [
        _pred("m1", model_version="tennis-elo-career-v1"),
        _pred("m2", model_version="other"),
    ]
    matches = [_match("m1"), _match("m2")]
    scored, summary = score_prediction_rows(
        preds,
        matches,
        model_version="tennis-elo-career-v1",
    )
    assert summary.n_scored == 1
    assert scored[0].model_version == "tennis-elo-career-v1"


def test_empty_summarize() -> None:
    summary = summarize_scored([])
    assert summary.n_scored == 0
    assert summary.model_brier is None
    assert summary.market_brier is None
