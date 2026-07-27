from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest

from backtest.harness import FoldConfig, run_backtest
from features.builder import MatchRecord
from models.naive import NaiveFrequencyModel
from models.poisson import PoissonModel

UTC = timezone.utc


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


def goal_hierarchy_series(rounds: int) -> list[MatchRecord]:
    """A outscores B outscores C outscores D; venues alternate by round."""
    pairings = [
        ("A", "B"), ("C", "D"), ("A", "C"), ("B", "D"), ("A", "D"), ("B", "C")
    ]
    strength = {"A": 3, "B": 2, "C": 1, "D": 0}
    matches: list[MatchRecord] = []
    day = 0
    for round_index in range(rounds):
        for pair_index, (first, second) in enumerate(pairings):
            home, away = (
                (first, second) if round_index % 2 == 0 else (second, first)
            )
            margin = abs(strength[home] - strength[away])
            if strength[home] > strength[away]:
                score = (1 + margin, 0)
            else:
                score = (0, 1 + margin)
            matches.append(
                match(f"r{round_index}p{pair_index}", day, home, away, score)
            )
            day += 1
    return matches


def test_attack_strengths_track_hand_built_goal_dominance() -> None:
    model = PoissonModel()
    model.fit(goal_hierarchy_series(6))

    strong = model.expected_goals(match("t1", 99, "A", "D", None))
    weak = model.expected_goals(match("t2", 99, "D", "A", None))

    assert strong[0] > strong[1]  # A at home vs D scores more than it concedes
    assert weak[0] < weak[1]  # D at home vs A still expected to lose the goals
    probs = model.predict_1x2(match("t1", 99, "A", "D", None))
    assert sum(probs) == pytest.approx(1.0)
    assert probs[0] > probs[2]


def test_equal_rates_give_symmetric_home_away_probabilities() -> None:
    model = PoissonModel()
    model.fit(goal_hierarchy_series(2))

    probs = model.rates_to_1x2(1.3, 1.3)

    assert probs[0] == pytest.approx(probs[2])
    assert sum(probs) == pytest.approx(1.0)


def test_btts_and_total_from_joint_matrix() -> None:
    model = PoissonModel()
    model.fit(goal_hierarchy_series(4))

    # Hand check: independent Poissons → P(BTTS) = 1 - P(H=0) - P(A=0) + P(H=A=0)
    lh, la = 1.2, 1.0
    import math

    p_h0 = math.exp(-lh)
    p_a0 = math.exp(-la)
    expected_btts = 1.0 - p_h0 - p_a0 + p_h0 * p_a0
    # Truncation renormalizes slightly; allow a small gap.
    assert model.rates_to_btts(lh, la) == pytest.approx(expected_btts, abs=0.02)

    # Over 2.5 should be between over 1.5 and over 3.5.
    over_15 = model.rates_to_total_over(lh, la, 1.5)
    over_25 = model.rates_to_total_over(lh, la, 2.5)
    over_35 = model.rates_to_total_over(lh, la, 3.5)
    assert over_15 > over_25 > over_35
    assert 0.0 < over_25 < 1.0

    m = match("prop", 200, "A", "B", None)
    assert 0.0 < model.predict_btts(m) < 1.0
    assert 0.0 < model.predict_total(m, 2.5) < 1.0


def test_unseen_teams_fall_back_to_neutral_strengths() -> None:
    model = PoissonModel()
    model.fit(goal_hierarchy_series(2))

    probs = model.predict_1x2(match("t", 99, "X", "Y", None))

    assert sum(probs) == pytest.approx(1.0)
    assert all(p > 0.0 for p in probs)


def test_poisson_beats_naive_on_goal_driven_strength_differences() -> None:
    series = goal_hierarchy_series(10)
    config = FoldConfig(n_folds=3, min_train_matches=10)

    naive = run_backtest(NaiveFrequencyModel, series, run_key="n", config=config)
    poisson = run_backtest(PoissonModel, series, run_key="p", config=config)

    assert poisson.aggregate.log_loss < naive.aggregate.log_loss
    assert poisson.aggregate.brier < naive.aggregate.brier
