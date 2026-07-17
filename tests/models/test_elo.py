from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backtest.harness import FoldConfig, run_backtest
from features.builder import MatchRecord
from models.elo import EloModel
from models.naive import NaiveFrequencyModel

UTC = timezone.utc

# Strict strength hierarchy: earlier letter always wins, home or away.
HIERARCHY = ["A", "B", "C", "D"]
PAIRINGS = [
    ("A", "B"), ("C", "D"), ("A", "C"), ("B", "D"), ("A", "D"), ("B", "C")
]


def match(
    match_id: str,
    day: int,
    home: str,
    away: str,
    score: tuple[int, int] | None,
) -> MatchRecord:
    return MatchRecord(
        id=match_id,
        season=2025,
        kickoff_at=datetime(2025, 3, 1, 20, tzinfo=UTC) + timedelta(days=day),
        home_team_id=home,
        away_team_id=away,
        status="FT" if score else "NS",
        home_score=score[0] if score else None,
        away_score=score[1] if score else None,
    )


def hierarchy_series(rounds: int) -> list[MatchRecord]:
    """Venues alternate every round so home side alone predicts nothing."""
    matches: list[MatchRecord] = []
    day = 0
    for round_index in range(rounds):
        for pair_index, (stronger, weaker) in enumerate(PAIRINGS):
            home, away = (
                (stronger, weaker) if round_index % 2 == 0 else (weaker, stronger)
            )
            score = (2, 0) if home == stronger else (0, 2)
            matches.append(
                match(f"r{round_index}p{pair_index}", day, home, away, score)
            )
            day += 1
    return matches


def test_probabilities_sum_to_one_and_favor_the_home_side_at_equal_rating() -> None:
    model = EloModel(k_factor=20.0, home_advantage=80.0)
    model.fit(hierarchy_series(2))
    probs = model.predict_1x2(match("t", 99, "X", "Y", None))  # both unseen

    assert sum(probs) == pytest.approx(1.0)
    assert probs[0] > probs[2]  # home advantage with equal ratings


def test_observing_results_moves_ratings_in_the_right_direction() -> None:
    model = EloModel(k_factor=20.0, home_advantage=0.0)
    model.fit([])
    baseline = model.predict_1x2(match("t0", 50, "A", "B", None))

    for index in range(5):
        model.observe(match(f"w{index}", index, "A", "B", (2, 0)))

    stronger = model.predict_1x2(match("t1", 60, "A", "B", None))
    assert stronger[0] > baseline[0]
    assert stronger[2] < baseline[2]


def test_fixed_hyperparameters_skip_the_grid_search() -> None:
    model = EloModel(k_factor=17.0, home_advantage=55.0)
    model.fit(hierarchy_series(6))

    assert model.fitted_parameters == (17.0, 55.0)


def test_grid_search_is_deterministic() -> None:
    series = hierarchy_series(10)
    first = EloModel()
    second = EloModel()

    first.fit(series)
    second.fit(list(reversed(series)))

    assert first.fitted_parameters == second.fitted_parameters


def test_elo_beats_naive_on_log_loss_where_strength_differences_exist() -> None:
    series = hierarchy_series(10)  # 60 matches, zero home-venue signal
    config = FoldConfig(n_folds=3, min_train_matches=10)

    naive = run_backtest(NaiveFrequencyModel, series, run_key="n", config=config)
    elo = run_backtest(EloModel, series, run_key="e", config=config)

    assert elo.aggregate.log_loss < naive.aggregate.log_loss
    assert elo.aggregate.brier < naive.aggregate.brier
