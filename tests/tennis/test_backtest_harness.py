"""Binary walk-forward harness tests (T3-1)."""

from __future__ import annotations

import math
from datetime import datetime, timedelta, timezone

import pytest

from tennis.backtest.harness import FoldConfig, generate_folds, run_backtest
from tennis.features.builder import TennisMatchRecord
from tennis.models.constant import ConstantProbabilityModel

UTC = timezone.utc


def match(
    match_id: str,
    day: int,
    player_a: str,
    player_b: str,
    winner: str | None,
    *,
    season: int = 2026,
    hour: int = 12,
    surface: str | None = "hard",
    set_scores: list[dict] | None = None,
) -> TennisMatchRecord:
    return TennisMatchRecord(
        id=match_id,
        season=season,
        scheduled_start_at=datetime(season, 5, 1, hour, tzinfo=UTC)
        + timedelta(days=day),
        player_a_id=player_a,
        player_b_id=player_b,
        status="completed" if winner else "scheduled",
        surface=surface,
        set_scores=set_scores,
        winner_player_id=winner,
    )


def twelve_match_season() -> list[TennisMatchRecord]:
    """Block 0 warmup; eval: 4 A-wins, 4 B-wins."""
    winners = [
        "A",
        "B",
        "A",
        "B",  # warmup
        "A",
        "A",
        "A",
        "A",  # fold 1
        "B",
        "B",
        "B",
        "B",  # fold 2
    ]
    return [
        match(f"m{i}", i, "A", "B", winners[i]) for i in range(12)
    ]


CONFIG = FoldConfig(n_folds=2, min_train_matches=4)


def test_constant_model_reproduces_hand_computed_metrics() -> None:
    run = run_backtest(
        lambda: ConstantProbabilityModel(0.6),
        twelve_match_season(),
        run_key="constant",
        config=CONFIG,
    )

    # 4 A-wins + 4 B-wins; p=0.6
    # Brier: 4*(0.4^2) + 4*(0.6^2) = 4*0.16 + 4*0.36 = 2.08 / 8 = 0.26
    assert run.aggregate.matches == 8
    assert run.aggregate.brier == pytest.approx(0.26)
    assert run.aggregate.log_loss == pytest.approx(
        -(4 * math.log(0.6) + 4 * math.log(0.4)) / 8
    )
    assert run.per_fold["2026-fold-1"].brier == pytest.approx(0.16)
    assert run.per_fold["2026-fold-2"].brier == pytest.approx(0.36)
    assert run.skipped_matches == 0
    assert "reliability" in run.metrics_payload()
    assert "ece" in run.metrics_payload()["aggregate"]


def test_within_season_folds_are_chronological_and_expanding() -> None:
    folds = generate_folds(twelve_match_season(), config=CONFIG)

    assert [fold.key for fold in folds] == ["2026-fold-1", "2026-fold-2"]
    previous_ids: set[str] = set()
    for fold in folds:
        max_train = max(m.scheduled_start_at for m in fold.train)
        min_eval = min(m.scheduled_start_at for m in fold.eval_matches)
        assert max_train < min_eval
        assert {m.id for m in fold.train} >= previous_ids
        assert {m.id for m in fold.train}.isdisjoint(
            {m.id for m in fold.eval_matches}
        )
        previous_ids = {m.id for m in fold.train} | {
            m.id for m in fold.eval_matches
        }
    assert {m.id for m in folds[1].train} == {f"m{i}" for i in range(8)}


def test_simultaneous_starts_never_straddle_a_fold_boundary() -> None:
    matches = [match(f"m{i}", i, "A", "B", "A") for i in range(4)] + [
        match("m4", 4, "A", "C", "A"),
        match("m5", 4, "B", "D", "B"),
    ] + [match(f"m{i}", i, "C", "D", "A") for i in range(6, 10)]

    folds = generate_folds(
        matches, config=FoldConfig(n_folds=1, min_train_matches=2)
    )
    for fold in folds:
        train_starts = {m.scheduled_start_at for m in fold.train}
        eval_starts = {m.scheduled_start_at for m in fold.eval_matches}
        assert train_starts.isdisjoint(eval_starts)


def test_batch_predictions_before_any_observe() -> None:
    events: list[tuple[str, str]] = []

    class Recording(ConstantProbabilityModel):
        def predict_proba(self, m: TennisMatchRecord) -> float:
            events.append(("predict", m.id))
            return 0.5

        def observe(self, m: TennisMatchRecord) -> None:
            events.append(("observe", m.id))

    matches = [match(f"m{i}", i, "A", "B", "A") for i in range(4)] + [
        match("e1", 10, "A", "C", "A"),
        match("e2", 10, "B", "D", "B"),
    ]
    run_backtest(
        Recording,
        matches,
        run_key="order",
        config=FoldConfig(n_folds=1, min_train_matches=2),
    )
    batch = [e for e in events if e[1] in {"e1", "e2"}]
    assert [kind for kind, _ in batch] == [
        "predict",
        "predict",
        "observe",
        "observe",
    ]


def test_none_predictions_counted_as_skipped() -> None:
    class SometimesNone(ConstantProbabilityModel):
        def predict_proba(self, m: TennisMatchRecord):
            return None if m.id == "m5" else 0.5

    run = run_backtest(
        SometimesNone,
        twelve_match_season(),
        run_key="skips",
        config=CONFIG,
    )
    assert run.skipped_matches == 1
    assert run.aggregate.matches == 7


def test_to_record_shape_for_tennis_backtest_runs() -> None:
    run = run_backtest(
        ConstantProbabilityModel,
        twelve_match_season(),
        run_key="shape",
        config=CONFIG,
        created_at=datetime(2026, 7, 26, tzinfo=UTC),
    )
    record = run.to_record()
    assert record["run_key"] == "shape"
    assert record["model_version"] == "tennis-constant-v1"
    assert "metrics" in record
    assert record["fold_config"]["scheme"] == "within-season-expanding"
