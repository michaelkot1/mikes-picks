"""T3-2…T3-6 model ladder walk-forward tests on synthetic fixtures."""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone

import pytest

from tennis.backtest.harness import FoldConfig, calibrate_run, run_backtest
from tennis.backtest.metrics import expected_calibration_error, summarize
from tennis.features.builder import RankingRecord, TennisMatchRecord
from tennis.features.ratings import (
    SURFACE_MODEL_VERSION,
    WELO_MODEL_VERSION,
    EloConfig,
    build_rating_states,
    normalize_surface,
    scoreline_actual_a,
)
from tennis.models.elo import CareerEloModel, SurfaceEloModel, WEloModel
from tennis.models.logistic import LogisticFeatureModel
from tennis.models.market import MarketImpliedModel
from tennis.models.rank import RankBaselineModel

UTC = timezone.utc
CONFIG = FoldConfig(n_folds=3, min_train_matches=8)


def match(
    match_id: str,
    day: int,
    player_a: str,
    player_b: str,
    winner: str,
    *,
    surface: str = "hard",
    set_scores: list[dict] | None = None,
    is_retirement: bool = False,
) -> TennisMatchRecord:
    return TennisMatchRecord(
        id=match_id,
        season=2026,
        scheduled_start_at=datetime(2026, 5, 1, 12, tzinfo=UTC)
        + timedelta(days=day),
        player_a_id=player_a,
        player_b_id=player_b,
        status="retired" if is_retirement else "completed",
        surface=surface,
        set_scores=set_scores,
        winner_player_id=winner,
        is_retirement=is_retirement,
    )


def strong_beats_weak_series(n: int = 48) -> list[TennisMatchRecord]:
    """S usually beats W; rankings and points agree."""
    matches: list[TennisMatchRecord] = []
    for i in range(n):
        # Mostly S wins; occasional upset so logistic has both classes.
        winner = "W" if i % 7 == 0 else "S"
        surface = ("hard", "clay", "grass")[i % 3]
        if winner == "S":
            scores = [{"set": 1, "a": 6, "b": 3}, {"set": 2, "a": 6, "b": 2}]
            # player_a is S on even days for variety
            if i % 2 == 0:
                matches.append(
                    match(
                        f"m{i}",
                        i,
                        "S",
                        "W",
                        "S",
                        surface=surface,
                        set_scores=scores,
                    )
                )
            else:
                matches.append(
                    match(
                        f"m{i}",
                        i,
                        "W",
                        "S",
                        "S",
                        surface=surface,
                        set_scores=[
                            {"set": 1, "a": 3, "b": 6},
                            {"set": 2, "a": 2, "b": 6},
                        ],
                    )
                )
        else:
            if i % 2 == 0:
                matches.append(
                    match(
                        f"m{i}",
                        i,
                        "S",
                        "W",
                        "W",
                        surface=surface,
                        set_scores=[
                            {"set": 1, "a": 4, "b": 6},
                            {"set": 2, "a": 6, "b": 7},
                            {"set": 3, "a": 3, "b": 6},
                        ],
                    )
                )
            else:
                matches.append(
                    match(
                        f"m{i}",
                        i,
                        "W",
                        "S",
                        "W",
                        surface=surface,
                        set_scores=[
                            {"set": 1, "a": 6, "b": 4},
                            {"set": 2, "a": 7, "b": 6},
                        ],
                    )
                )
    return matches


def rankings_for_series() -> list[RankingRecord]:
    return [
        RankingRecord(
            player_id="S",
            as_of_date=date(2026, 4, 1),
            tour="ATP",
            rank=5,
            points=4000,
        ),
        RankingRecord(
            player_id="W",
            as_of_date=date(2026, 4, 1),
            tour="ATP",
            rank=80,
            points=800,
        ),
    ]


def test_rank_baseline_reports_via_harness() -> None:
    ranks = rankings_for_series()
    run = run_backtest(
        lambda: RankBaselineModel(ranks),
        strong_beats_weak_series(),
        run_key="rank",
        config=CONFIG,
    )
    assert run.model_version == "tennis-rank-baseline-v1"
    assert run.aggregate.matches > 0
    assert run.aggregate.log_loss < math.log(2.0)


def test_career_elo_does_not_update_with_predicted_match() -> None:
    events: list[str] = []

    class Probe(CareerEloModel):
        def predict_proba(self, m: TennisMatchRecord) -> float:
            before = dict(self._ratings)
            p = super().predict_proba(m)
            assert self._ratings == before  # no mutation in predict
            events.append(m.id)
            return p  # type: ignore[return-value]

    matches = strong_beats_weak_series(24)
    run_backtest(
        Probe,
        matches,
        run_key="elo-leak",
        config=FoldConfig(n_folds=2, min_train_matches=6),
    )
    assert events  # predicted something


def test_career_elo_vs_rank_on_walk_forward() -> None:
    ranks = rankings_for_series()
    matches = strong_beats_weak_series()
    rank_run = run_backtest(
        lambda: RankBaselineModel(ranks),
        matches,
        run_key="rank",
        config=CONFIG,
    )
    elo_run = run_backtest(
        CareerEloModel,
        matches,
        run_key="elo",
        config=CONFIG,
        ratings_model_version="tennis-elo-career-v1",
    )
    # On this synthetic ladder Elo should not be catastrophically worse.
    assert elo_run.aggregate.log_loss < rank_run.aggregate.log_loss + 0.15
    assert elo_run.aggregate.brier < 0.35


def test_surface_elo_version_and_strata() -> None:
    matches = strong_beats_weak_series(30)
    states = build_rating_states(matches, config=EloConfig.surface())
    assert all(s.model_version == SURFACE_MODEL_VERSION for s in states)
    assert any(s.surface == "clay" for s in states)
    assert normalize_surface("Red Clay") == "clay"

    run = run_backtest(
        SurfaceEloModel,
        matches,
        run_key="surface",
        config=FoldConfig(n_folds=2, min_train_matches=8),
        ratings_model_version=SURFACE_MODEL_VERSION,
    )
    career = run_backtest(
        CareerEloModel,
        matches,
        run_key="career",
        config=FoldConfig(n_folds=2, min_train_matches=8),
    )
    assert run.model_version == SURFACE_MODEL_VERSION
    # Both should produce finite metrics; surface may or may not win on tiny N.
    assert run.aggregate.matches == career.aggregate.matches


def test_welo_uses_set_scores_and_excludes_retirements() -> None:
    clean = match(
        "c1",
        1,
        "A",
        "B",
        "A",
        set_scores=[{"set": 1, "a": 6, "b": 1}, {"set": 2, "a": 6, "b": 2}],
    )
    assert scoreline_actual_a(clean) == pytest.approx(1.0)
    three = match(
        "c2",
        2,
        "A",
        "B",
        "A",
        set_scores=[
            {"set": 1, "a": 6, "b": 4},
            {"set": 2, "a": 3, "b": 6},
            {"set": 3, "a": 6, "b": 3},
        ],
    )
    assert scoreline_actual_a(three) == pytest.approx(2 / 3)

    retired = match(
        "r1",
        3,
        "A",
        "B",
        "B",
        is_retirement=True,
        set_scores=[{"set": 1, "a": 3, "b": 6}],
    )
    assert not retired.counts_for_strength

    matches = strong_beats_weak_series(36)
    welo = run_backtest(
        WEloModel,
        matches,
        run_key="welo",
        config=CONFIG,
        ratings_model_version=WELO_MODEL_VERSION,
    )
    career = run_backtest(CareerEloModel, matches, run_key="career", config=CONFIG)
    surface = run_backtest(
        SurfaceEloModel, matches, run_key="surface", config=CONFIG
    )
    assert welo.model_version == WELO_MODEL_VERSION
    # Ladder compare: all three report; WElo should be in the same ballpark.
    for run in (welo, career, surface):
        assert run.aggregate.log_loss < 1.0
        assert run.aggregate.brier < 0.4


def test_logistic_reports_via_harness() -> None:
    ranks = rankings_for_series()
    matches = strong_beats_weak_series(60)
    base = run_backtest(
        lambda: LogisticFeatureModel(ranks),
        matches,
        run_key="logistic",
        config=FoldConfig(n_folds=4, min_train_matches=10),
        feature_set_version="tennis-prematch-v1",
    )
    assert base.model_version == "tennis-logistic-v1"
    assert base.aggregate.matches > 20
    assert base.aggregate.log_loss < math.log(2.0) + 0.1


def test_isotonic_calibration_improves_overconfident_model() -> None:
    """T3-6 calibration discipline: earlier folds only; ECE↓ without LL blowup."""

    class Overconfident:
        model_version = "overconfident-test-v1"

        def fit(self, train: list[TennisMatchRecord]) -> None:
            del train

        def predict_proba(self, m: TennisMatchRecord) -> float:
            # Always shout 90% for player A; A wins ~60% in this series.
            del m
            return 0.9

    # Player A wins 60% of matches; model always predicts 0.9.
    matches: list[TennisMatchRecord] = []
    for i in range(100):
        winner = "A" if i % 5 in (0, 1, 2) else "B"
        matches.append(match(f"m{i}", i, "A", "B", winner))

    config = FoldConfig(n_folds=3, min_train_matches=10)
    base = run_backtest(Overconfident, matches, run_key="base", config=config)
    calibrated = calibrate_run(base, run_key="cal")

    covered = [r for r in base.predictions if r.fold_index >= 1]
    base_ece = expected_calibration_error(
        [r.prob_a for r in covered], [r.outcome_a for r in covered]
    )
    base_ll = summarize(
        [r.prob_a for r in covered], [r.outcome_a for r in covered]
    ).log_loss

    assert calibrated.aggregate.matches == len(covered)
    assert calibrated.ece < base_ece
    assert calibrated.aggregate.log_loss < base_ll + 0.05
    assert 0 not in {r.fold_index for r in calibrated.predictions}
    assert calibrated.model_version == "overconfident-test-v1+isotonic-v1"


def test_market_baseline_skips_cleanly_without_snapshots() -> None:
    run = run_backtest(
        MarketImpliedModel,
        strong_beats_weak_series(24),
        run_key="market",
        config=FoldConfig(n_folds=2, min_train_matches=6),
    )
    assert run.aggregate.matches == 0
    assert run.skipped_matches > 0
    assert run.model_version == "tennis-market-implied-v1"
