"""Walk-forward blind test for best-of-3 set-score models (T9-F11).

Reuses ``harness.generate_folds`` so chronology handling stays in one place:
matches are never shuffled, folds expand forward in time, and a model only
``observe``s a result after every match in the same start-time batch has
been predicted.

Eligible matches must satisfy both filters:

* ``counts_for_form_and_elo`` — finished, has a winner, not a retirement or
  walkover; and
* ``parse_completed_sets`` yields a coherent best-of-3 scoreline (two or
  three decisive sets whose set winner matches the recorded match winner).

Metrics are multiclass-first because the target is a scoreline
distribution: log loss and Brier over the four classes, exact-scoreline hit
rate, per-set winner accuracy, and total-games MAE. A binary match-winner
summary rides along so the set-score layer can be compared against the
match models it is derived from.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterable, Sequence

from tennis.backtest.harness import FoldConfig, generate_folds
from tennis.backtest.metrics import MetricSummary, summarize
from tennis.backtest.set_loss import parse_completed_sets
from tennis.features.builder import TennisMatchRecord, _start_batches
from tennis.models.base import match_player_a_won
from tennis.models.set_score import SCORELINES, SetScoreModel, SetScorePrediction

_LOG_EPS = 1e-15

SKIP_NO_SCORELINE = "no_parseable_scoreline"
SKIP_MODEL_NONE = "model_returned_none"


@dataclass(frozen=True)
class SetScoreOutcome:
    """The realized best-of-3 scoreline for one clean finished match."""

    match_id: str
    scheduled_start_at: datetime
    season: int
    scoreline: str
    set_winners: tuple[str, ...]
    sets_played: int
    total_games: int
    a_won: int

    def to_payload(self) -> dict[str, object]:
        return {
            "match_id": self.match_id,
            "scheduled_start_at": self.scheduled_start_at.isoformat(),
            "season": self.season,
            "scoreline": self.scoreline,
            "sets_played": self.sets_played,
            "total_games": self.total_games,
            "a_won": self.a_won,
        }


def actual_scoreline(match: TennisMatchRecord) -> SetScoreOutcome | None:
    """Realized best-of-3 scoreline, or ``None`` when the match is unusable."""
    if not match.counts_for_strength:
        return None
    if match.best_of is not None and int(match.best_of) != 3:
        return None
    completed = parse_completed_sets(match.set_scores)
    if len(completed) not in (2, 3):
        return None
    set_winners = tuple(winner for _, _, _, winner in completed)
    a_sets = sum(1 for winner in set_winners if winner == "A")
    b_sets = len(set_winners) - a_sets
    if max(a_sets, b_sets) != 2:
        return None
    try:
        a_won = match_player_a_won(match)
    except ValueError:
        return None
    # A scoreline that disagrees with the recorded winner means the row is
    # incomplete or mis-normalized; drop it rather than train on the conflict.
    if (a_sets == 2) != bool(a_won):
        return None
    return SetScoreOutcome(
        match_id=match.id,
        scheduled_start_at=match.scheduled_start_at,
        season=match.season,
        scoreline=f"{a_sets}-{b_sets}",
        set_winners=set_winners,
        sets_played=len(completed),
        total_games=sum(games_a + games_b for _, games_a, games_b, _ in completed),
        a_won=a_won,
    )


def build_set_score_dataset(
    matches: Iterable[TennisMatchRecord],
) -> list[SetScoreOutcome]:
    """Chronological realized scorelines for every eligible match."""
    outcomes = [
        outcome
        for outcome in (actual_scoreline(match) for match in matches)
        if outcome is not None
    ]
    outcomes.sort(key=lambda outcome: (outcome.scheduled_start_at, outcome.match_id))
    return outcomes


@dataclass(frozen=True)
class SetScoreMetrics:
    matches: int
    multiclass_log_loss: float
    multiclass_brier: float
    exact_scoreline_hit_rate: float
    per_set_winner_accuracy: float
    sets_scored: int
    expected_games_mae: float
    match_winner: MetricSummary

    def to_payload(self) -> dict[str, object]:
        return {
            "matches": self.matches,
            "multiclass_log_loss": self.multiclass_log_loss,
            "multiclass_brier": self.multiclass_brier,
            "exact_scoreline_hit_rate": self.exact_scoreline_hit_rate,
            "per_set_winner_accuracy": self.per_set_winner_accuracy,
            "sets_scored": self.sets_scored,
            "expected_games_mae": self.expected_games_mae,
            "match_winner": self.match_winner.to_payload(),
        }


@dataclass(frozen=True)
class SetScoreRecord:
    fold_key: str
    fold_index: int
    prediction: SetScorePrediction
    outcome: SetScoreOutcome

    def to_payload(self) -> dict[str, object]:
        return {
            "fold_key": self.fold_key,
            "fold_index": self.fold_index,
            "prediction": self.prediction.to_payload(),
            "outcome": self.outcome.to_payload(),
        }


@dataclass(frozen=True)
class SetScoreBacktestRun:
    run_key: str
    model_version: str
    fold_scheme: str
    fold_config: dict[str, object]
    aggregate: SetScoreMetrics
    per_fold: dict[str, SetScoreMetrics]
    records: tuple[SetScoreRecord, ...]
    skipped_total: int
    skipped_by_reason: dict[str, int]
    created_at: datetime
    notes: tuple[str, ...] = field(default_factory=tuple)

    def to_payload(self, *, include_records: bool = False) -> dict[str, object]:
        payload: dict[str, object] = {
            "run_key": self.run_key,
            "model_version": self.model_version,
            "fold_scheme": self.fold_scheme,
            "fold_config": dict(self.fold_config),
            "scoreline_classes": list(SCORELINES),
            "aggregate": self.aggregate.to_payload(),
            "per_fold": {
                key: metrics.to_payload() for key, metrics in self.per_fold.items()
            },
            "skipped_total": self.skipped_total,
            "skipped_by_reason": dict(self.skipped_by_reason),
            "notes": list(self.notes),
            "created_at": _iso_utc(self.created_at),
        }
        if include_records:
            payload["records"] = [record.to_payload() for record in self.records]
        return payload


def score_set_score_predictions(
    pairs: Sequence[tuple[SetScorePrediction, SetScoreOutcome]],
) -> SetScoreMetrics:
    """Multiclass + per-set + games metrics over aligned prediction/outcome pairs."""
    if not pairs:
        return SetScoreMetrics(
            matches=0,
            multiclass_log_loss=float("nan"),
            multiclass_brier=float("nan"),
            exact_scoreline_hit_rate=float("nan"),
            per_set_winner_accuracy=float("nan"),
            sets_scored=0,
            expected_games_mae=float("nan"),
            match_winner=summarize([], []),
        )
    log_losses: list[float] = []
    briers: list[float] = []
    hits = 0
    games_errors: list[float] = []
    set_hits = 0
    set_total = 0
    for prediction, outcome in pairs:
        probs = prediction.scoreline_probabilities
        truth = max(min(probs.get(outcome.scoreline, 0.0), 1.0), _LOG_EPS)
        log_losses.append(-math.log(truth))
        briers.append(
            sum(
                (probs.get(label, 0.0) - (1.0 if label == outcome.scoreline else 0.0))
                ** 2
                for label in SCORELINES
            )
        )
        hits += int(prediction.most_likely_scoreline() == outcome.scoreline)
        games_errors.append(
            abs(prediction.expected_total_games - float(outcome.total_games))
        )
        for index, winner in enumerate(outcome.set_winners):
            p_set = prediction.p_set_a_wins[
                min(index, len(prediction.p_set_a_wins) - 1)
            ]
            predicted = "A" if p_set >= 0.5 else "B"
            set_hits += int(predicted == winner)
            set_total += 1
    count = len(pairs)
    return SetScoreMetrics(
        matches=count,
        multiclass_log_loss=sum(log_losses) / count,
        multiclass_brier=sum(briers) / count,
        exact_scoreline_hit_rate=hits / count,
        per_set_winner_accuracy=(set_hits / set_total if set_total else float("nan")),
        sets_scored=set_total,
        expected_games_mae=sum(games_errors) / count,
        match_winner=summarize(
            [prediction.p_match_a for prediction, _ in pairs],
            [outcome.a_won for _, outcome in pairs],
        ),
    )


def run_set_score_backtest(
    model_factory: Callable[[], SetScoreModel],
    matches: Iterable[TennisMatchRecord],
    *,
    run_key: str,
    config: FoldConfig = FoldConfig(),
    notes: Sequence[str] = (),
    created_at: datetime | None = None,
) -> SetScoreBacktestRun:
    """Fit a fresh set-score model per fold and score its eval window."""
    all_matches = list(matches)
    folds = generate_folds(all_matches, config=config)
    if not folds:
        raise ValueError("no usable folds: not enough finished matches")

    records: list[SetScoreRecord] = []
    skipped_by_reason: dict[str, int] = {}
    model_version: str | None = None
    for fold in folds:
        model = model_factory()
        model_version = model.model_version
        model.fit(list(fold.train))
        for _, batch in _start_batches(list(fold.eval_matches)):
            for match in batch:
                outcome = actual_scoreline(match)
                if outcome is None:
                    _bump(skipped_by_reason, SKIP_NO_SCORELINE)
                    continue
                prediction = model.predict_set_score(match)
                if prediction is None:
                    reason = model.skip_reason(match) or SKIP_MODEL_NONE
                    _bump(skipped_by_reason, reason.split(":", 1)[0])
                    continue
                records.append(
                    SetScoreRecord(
                        fold_key=fold.key,
                        fold_index=fold.index,
                        prediction=prediction,
                        outcome=outcome,
                    )
                )
            # Results become visible only after the whole batch is predicted.
            observe = getattr(model, "observe", None)
            if observe is not None:
                for match in batch:
                    observe(match)

    assert model_version is not None
    per_fold = {
        fold.key: score_set_score_predictions(
            [
                (record.prediction, record.outcome)
                for record in records
                if record.fold_key == fold.key
            ]
        )
        for fold in folds
        if any(record.fold_key == fold.key for record in records)
    }
    return SetScoreBacktestRun(
        run_key=run_key,
        model_version=model_version,
        fold_scheme=(
            "across-seasons"
            if folds[0].key.startswith("season-")
            else "within-season-expanding"
        ),
        fold_config=config.to_payload(),
        aggregate=score_set_score_predictions(
            [(record.prediction, record.outcome) for record in records]
        ),
        per_fold=per_fold,
        records=tuple(records),
        skipped_total=sum(skipped_by_reason.values()),
        skipped_by_reason=dict(sorted(skipped_by_reason.items())),
        created_at=created_at or datetime.now(timezone.utc),
        notes=tuple(notes)
        or (
            "Best-of-3 scoreline distribution; retirements / walkovers excluded.",
            "No Kalshi per-set market — diagnostics only, not a tradeable edge.",
        ),
    )


def _bump(counter: dict[str, int], key: str) -> None:
    counter[key] = counter.get(key, 0) + 1


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


__all__ = [
    "SKIP_MODEL_NONE",
    "SKIP_NO_SCORELINE",
    "SetScoreBacktestRun",
    "SetScoreMetrics",
    "SetScoreOutcome",
    "SetScoreRecord",
    "actual_scoreline",
    "build_set_score_dataset",
    "run_set_score_backtest",
    "score_set_score_predictions",
]
