"""T9-F11 set-score baseline model: shape, marginals, and skip behaviour."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tennis.features.builder import TennisMatchRecord
from tennis.models.set_score import (
    SCORELINES,
    EloSetScoreModel,
    best_of_three_match_probability,
    per_set_probability_from_match,
)

UTC = timezone.utc


def _match(
    match_id: str,
    *,
    day: int,
    player_a: str = "A",
    player_b: str = "B",
    scores: list[dict] | None = None,
    winner: str | None = None,
    status: str = "completed",
    best_of: int | None = None,
) -> TennisMatchRecord:
    return TennisMatchRecord(
        id=match_id,
        season=2026,
        scheduled_start_at=datetime(2026, 5, 1, 12, tzinfo=UTC) + timedelta(days=day),
        player_a_id=player_a,
        player_b_id=player_b,
        status=status,
        set_scores=scores,
        winner_player_id=winner,
        best_of=best_of,
    )


def _history(pairs: int = 12) -> list[TennisMatchRecord]:
    """Alternating straight-set / deciding-set wins for both A and B."""
    matches: list[TennisMatchRecord] = []
    for index in range(pairs):
        matches.append(
            _match(
                f"h{index}a",
                day=index * 2,
                scores=[{"set": 1, "a": 6, "b": 4}, {"set": 2, "a": 6, "b": 3}],
                winner="A",
            )
        )
        matches.append(
            _match(
                f"h{index}b",
                day=index * 2 + 1,
                scores=[
                    {"set": 1, "a": 6, "b": 4},
                    {"set": 2, "a": 3, "b": 6},
                    {"set": 3, "a": 4, "b": 6},
                ],
                winner="B",
            )
        )
    return matches


def test_per_set_inversion_round_trips() -> None:
    for p_set in (0.35, 0.5, 0.62, 0.8):
        p_match = best_of_three_match_probability(p_set)
        assert per_set_probability_from_match(p_match) == pytest.approx(
            p_set, abs=1e-6
        )
    # A 50/50 match implies 50/50 sets; favourites are less dominant per set.
    assert per_set_probability_from_match(0.5) == pytest.approx(0.5, abs=1e-6)
    assert 0.5 < per_set_probability_from_match(0.75) < 0.75


def test_distribution_sums_to_one_and_preserves_match_marginal() -> None:
    model = EloSetScoreModel()
    model.fit(_history())
    target = _match("t1", day=100, status="scheduled")

    prediction = model.predict_set_score(target)
    assert prediction is not None
    probabilities = prediction.scoreline_probabilities
    assert set(probabilities) == set(SCORELINES)
    assert sum(probabilities.values()) == pytest.approx(1.0)
    # P(A wins) implied by the scoreline distribution must equal the Elo P.
    assert probabilities["2-0"] + probabilities["2-1"] == pytest.approx(
        prediction.p_match_a
    )
    assert 2.0 <= prediction.expected_sets <= 3.0
    assert prediction.expected_total_games > 0.0
    assert prediction.most_likely_scoreline() in SCORELINES


def test_favourite_gets_more_mass_on_winning_scorelines() -> None:
    model = EloSetScoreModel()
    history = _history()
    # Give A a long unbeaten run against a third player so Elo favours A.
    for index in range(20):
        history.append(
            _match(
                f"fav{index}",
                day=200 + index,
                player_b="C",
                scores=[{"set": 1, "a": 6, "b": 1}, {"set": 2, "a": 6, "b": 2}],
                winner="A",
            )
        )
    model.fit(history)

    prediction = model.predict_set_score(
        _match("t2", day=300, player_b="C", status="scheduled")
    )
    assert prediction is not None
    probabilities = prediction.scoreline_probabilities
    assert prediction.p_match_a > 0.6
    assert probabilities["2-0"] > probabilities["0-2"]
    assert prediction.p_set_a > 0.5


def test_skips_unknown_players_and_best_of_five() -> None:
    model = EloSetScoreModel()
    model.fit(_history())

    unknown = _match("u1", day=100, player_a="X", player_b="Y", status="scheduled")
    assert model.predict_set_score(unknown) is None
    reason = model.skip_reason(unknown)
    assert reason is not None and reason.startswith("insufficient_history")

    slam = _match("bo5", day=100, status="scheduled", best_of=5)
    assert model.predict_set_score(slam) is None
    assert (model.skip_reason(slam) or "").startswith("unsupported_best_of")


def test_retirements_do_not_count_toward_sufficiency() -> None:
    model = EloSetScoreModel(min_prior_matches=3, min_prior_sets=6)
    retired = [
        TennisMatchRecord(
            id=f"r{index}",
            season=2026,
            scheduled_start_at=datetime(2026, 5, 1, 12, tzinfo=UTC)
            + timedelta(days=index),
            player_a_id="A",
            player_b_id="B",
            status="retired",
            set_scores=[{"set": 1, "a": 6, "b": 4}],
            winner_player_id="A",
            is_retirement=True,
        )
        for index in range(10)
    ]
    model.fit(retired)
    target = _match("t3", day=100, status="scheduled")
    assert model.predict_set_score(target) is None


def test_observe_updates_history_between_batches() -> None:
    model = EloSetScoreModel(min_prior_matches=2, min_prior_sets=4)
    target = _match("t4", day=100, status="scheduled")
    assert model.predict_set_score(target) is None

    for index in range(3):
        model.observe(
            _match(
                f"o{index}",
                day=index,
                scores=[{"set": 1, "a": 6, "b": 4}, {"set": 2, "a": 6, "b": 3}],
                winner="A",
            )
        )
    assert model.predict_set_score(target) is not None
