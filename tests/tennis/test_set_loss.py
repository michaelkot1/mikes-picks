"""Offline first-set-loss parsing and walk-forward baseline (T7.5-2)."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from tennis.backtest.set_loss import (
    build_first_set_loss_dataset,
    empirical_comeback_rate,
    first_set_loss_event,
    parse_completed_sets,
    set_winner_side,
    walk_forward_comeback_baseline,
)
from tennis.features.builder import TennisMatchRecord

UTC = timezone.utc


def _match(
    match_id: str,
    *,
    day: int,
    scores: list[dict],
    winner: str,
    retirement: bool = False,
) -> TennisMatchRecord:
    return TennisMatchRecord(
        id=match_id,
        season=2026,
        scheduled_start_at=datetime(2026, 5, 1, 12, tzinfo=UTC) + timedelta(days=day),
        player_a_id="A",
        player_b_id="B",
        status="completed",
        set_scores=scores,
        winner_player_id=winner,
        is_retirement=retirement,
    )


def test_parse_completed_sets_and_winner_side() -> None:
    assert set_winner_side(6, 4) == "A"
    assert set_winner_side(3, 6) == "B"
    assert set_winner_side(6, 6) is None
    assert parse_completed_sets(
        [{"set": 1, "a": 6, "b": 4}, {"set": 2, "a": 3, "b": 6}]
    ) == [(1, 6, 4, "A"), (2, 3, 6, "B")]


def test_first_set_loss_comeback_and_straight_sets() -> None:
    # B loses set 1, wins match (comeback).
    comeback = first_set_loss_event(
        _match(
            "c1",
            day=0,
            scores=[{"set": 1, "a": 6, "b": 4}, {"set": 2, "a": 3, "b": 6}, {"set": 3, "a": 2, "b": 6}],
            winner="B",
        )
    )
    assert comeback is not None
    assert comeback.set_loser_side == "B"
    assert comeback.set_loser_won_match is True
    assert comeback.is_first_set is True

    # A wins set 1 and match — A's opponent (B) is the set-loser and loses match.
    straight = first_set_loss_event(
        _match(
            "s1",
            day=1,
            scores=[{"set": 1, "a": 6, "b": 4}, {"set": 2, "a": 6, "b": 2}],
            winner="A",
        )
    )
    assert straight is not None
    assert straight.set_loser_side == "B"
    assert straight.set_loser_won_match is False


def test_skips_retirement_and_incomplete_scores() -> None:
    assert (
        first_set_loss_event(
            _match(
                "r1",
                day=0,
                scores=[{"set": 1, "a": 6, "b": 3}],
                winner="B",
                retirement=True,
            )
        )
        is None
    )
    assert (
        first_set_loss_event(
            _match("bad", day=0, scores=[{"set": 1, "a": 6, "b": 6}], winner="A")
        )
        is None
    )


def test_dataset_order_and_empirical_rate() -> None:
    matches = [
        _match(
            "m0",
            day=0,
            scores=[{"set": 1, "a": 6, "b": 4}, {"set": 2, "a": 6, "b": 1}],
            winner="A",
        ),
        _match(
            "m1",
            day=1,
            scores=[
                {"set": 1, "a": 6, "b": 4},
                {"set": 2, "a": 2, "b": 6},
                {"set": 3, "a": 3, "b": 6},
            ],
            winner="B",
        ),
    ]
    events = build_first_set_loss_dataset(matches)
    assert [e.match_id for e in events] == ["m0", "m1"]
    # Both events: set-loser is B; B loses m0, wins m1 → 50% comeback.
    assert empirical_comeback_rate(events) == pytest.approx(0.5)


def test_walk_forward_comeback_baseline_no_shuffle() -> None:
    matches: list[TennisMatchRecord] = []
    # 40 non-comebacks then 20 comebacks — expanding folds must not peek ahead.
    for i in range(40):
        matches.append(
            _match(
                f"n{i}",
                day=i,
                scores=[{"set": 1, "a": 6, "b": 3}, {"set": 2, "a": 6, "b": 2}],
                winner="A",
            )
        )
    for i in range(20):
        matches.append(
            _match(
                f"c{i}",
                day=40 + i,
                scores=[
                    {"set": 1, "a": 6, "b": 4},
                    {"set": 2, "a": 1, "b": 6},
                    {"set": 3, "a": 2, "b": 6},
                ],
                winner="B",
            )
        )
    events = build_first_set_loss_dataset(matches)
    run = walk_forward_comeback_baseline(events, n_folds=3, min_train=20)
    assert run is not None
    assert run.aggregate.matches > 0
    # First fold train is early non-comebacks → near-zero rate predicted.
    assert run.folds[0].empirical_comeback_rate == pytest.approx(0.0)
    assert "No Kalshi" in run.notes[1]
