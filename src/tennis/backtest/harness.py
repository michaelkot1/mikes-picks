"""Season-aware walk-forward (rolling-origin) harness for binary tennis.

Fold scheme (documented honestly):

* **Across seasons**: when matches span multiple seasons, each season after
  the earliest becomes one fold — train on every finished match from
  strictly earlier seasons, evaluate on the held-out season.
* **Within season** (typical for thin LiveTennis history ~2026-04+): the
  season is split into ``n_folds + 1`` chronological blocks; block 0 only
  warms the first train window, and each later block is evaluated with an
  expanding train set of every strictly earlier match.

Chronology guarantees: matches are ordered by (scheduled_start_at, id);
simultaneous starts stay in the same block. Within a fold the harness
predicts every match of a start-time batch before letting sequential
models (``observe``) see any result from that batch.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Callable, Iterable, Sequence

from tennis.backtest.metrics import (
    MetricSummary,
    expected_calibration_error,
    reliability_table,
    summarize,
)
from tennis.features.builder import TennisMatchRecord, _start_batches
from tennis.models.base import (
    BinaryMatchModel,
    match_player_a_won,
    validate_probability,
)
from tennis.models.calibration import fit_binary_calibrator

FOLD_SCHEME_ACROSS_SEASONS = "across-seasons"
FOLD_SCHEME_WITHIN_SEASON = "within-season-expanding"


@dataclass(frozen=True)
class FoldConfig:
    n_folds: int = 5
    min_train_matches: int = 30

    def to_payload(self) -> dict[str, object]:
        return {
            "n_folds": self.n_folds,
            "min_train_matches": self.min_train_matches,
        }


@dataclass(frozen=True)
class Fold:
    key: str
    index: int
    season: int
    train: tuple[TennisMatchRecord, ...]
    eval_matches: tuple[TennisMatchRecord, ...]


@dataclass(frozen=True)
class PredictionRecord:
    fold_key: str
    fold_index: int
    season: int
    match_id: str
    scheduled_start_at: datetime
    prob_a: float
    outcome_a: int


@dataclass(frozen=True)
class BacktestRun:
    run_key: str
    model_version: str
    fold_scheme: str
    fold_config: dict[str, object]
    aggregate: MetricSummary
    per_fold: dict[str, MetricSummary]
    per_season: dict[str, MetricSummary]
    reliability: list[dict[str, float]]
    ece: float
    predictions: tuple[PredictionRecord, ...]
    skipped_matches: int
    notes: str | None
    created_at: datetime
    feature_set_version: str | None = None
    ratings_model_version: str | None = None
    extra_metrics: dict[str, object] = field(default_factory=dict)

    def metrics_payload(self) -> dict[str, object]:
        payload: dict[str, object] = {
            "aggregate": {**self.aggregate.to_payload(), "ece": self.ece},
            "per_fold": {
                key: summary.to_payload()
                for key, summary in self.per_fold.items()
            },
            "per_season": {
                key: summary.to_payload()
                for key, summary in self.per_season.items()
            },
            "reliability": self.reliability,
            "fold_scheme": self.fold_scheme,
        }
        payload.update(self.extra_metrics)
        return payload

    def to_record(self) -> dict[str, object]:
        per_fold_counts = {
            key: summary.matches for key, summary in self.per_fold.items()
        }
        return {
            "run_key": self.run_key,
            "model_version": self.model_version,
            "feature_set_version": self.feature_set_version,
            "ratings_model_version": self.ratings_model_version,
            "fold_config": {**self.fold_config, "scheme": self.fold_scheme},
            "metrics": self.metrics_payload(),
            "predictions_summary": {
                "evaluated_matches": self.aggregate.matches,
                "skipped_matches": self.skipped_matches,
                "per_fold_counts": per_fold_counts,
            },
            "notes": self.notes,
            "created_at": _iso_utc(self.created_at),
        }


def generate_folds(
    matches: Iterable[TennisMatchRecord],
    *,
    config: FoldConfig = FoldConfig(),
) -> list[Fold]:
    """Season-aware rolling-origin folds over finished matches with a winner."""
    finished = sorted(
        (
            match
            for match in matches
            if match.is_finished and match.winner_player_id is not None
        ),
        key=lambda match: (match.scheduled_start_at, match.id),
    )
    if not finished:
        return []
    seasons = sorted({match.season for match in finished})
    if len(seasons) > 1:
        return _across_season_folds(finished, seasons, config)
    return _within_season_folds(finished, seasons[0], config)


def _across_season_folds(
    finished: list[TennisMatchRecord],
    seasons: list[int],
    config: FoldConfig,
) -> list[Fold]:
    folds: list[Fold] = []
    for index, season in enumerate(seasons[1:]):
        train = tuple(match for match in finished if match.season < season)
        eval_matches = tuple(
            match for match in finished if match.season == season
        )
        if len(train) < config.min_train_matches or not eval_matches:
            continue
        folds.append(
            Fold(
                key=f"season-{season}",
                index=index,
                season=season,
                train=train,
                eval_matches=eval_matches,
            )
        )
    return folds


def _within_season_folds(
    finished: list[TennisMatchRecord],
    season: int,
    config: FoldConfig,
) -> list[Fold]:
    if config.n_folds < 1:
        raise ValueError("n_folds must be at least 1")
    blocks: list[list[TennisMatchRecord]] = [[] for _ in range(config.n_folds + 1)]
    total = len(finished)
    position = 0
    for _, batch in _start_batches(finished):
        # A whole start-time batch lands in one block so simultaneous matches
        # can never straddle a train/eval boundary.
        block_index = min(
            position * (config.n_folds + 1) // total, config.n_folds
        )
        blocks[block_index].extend(batch)
        position += len(batch)

    folds: list[Fold] = []
    for block_index in range(1, config.n_folds + 1):
        eval_matches = tuple(blocks[block_index])
        train = tuple(
            match
            for block in blocks[:block_index]
            for match in block
        )
        if len(train) < config.min_train_matches or not eval_matches:
            continue
        folds.append(
            Fold(
                key=f"{season}-fold-{block_index}",
                index=block_index - 1,
                season=season,
                train=train,
                eval_matches=eval_matches,
            )
        )
    return folds


def run_backtest(
    model_factory: Callable[[], BinaryMatchModel],
    matches: Iterable[TennisMatchRecord],
    *,
    run_key: str,
    config: FoldConfig = FoldConfig(),
    notes: str | None = None,
    created_at: datetime | None = None,
    feature_set_version: str | None = None,
    ratings_model_version: str | None = None,
) -> BacktestRun:
    """Fit a fresh model per fold and score its eval window chronologically."""
    folds = generate_folds(matches, config=config)
    if not folds:
        raise ValueError("no usable folds: not enough finished matches")

    predictions: list[PredictionRecord] = []
    skipped = 0
    model_version: str | None = None
    fold_keys = [fold.key for fold in folds]
    for fold in folds:
        model = model_factory()
        model_version = model.model_version
        model.fit(list(fold.train))
        for _, batch in _start_batches(list(fold.eval_matches)):
            for match in batch:
                prob = model.predict_proba(match)
                if prob is None:
                    skipped += 1
                    continue
                predictions.append(
                    PredictionRecord(
                        fold_key=fold.key,
                        fold_index=fold.index,
                        season=fold.season,
                        match_id=match.id,
                        scheduled_start_at=match.scheduled_start_at,
                        prob_a=validate_probability(prob),
                        outcome_a=match_player_a_won(match),
                    )
                )
            # Results become visible only after the whole batch is predicted.
            observe = getattr(model, "observe", None)
            if observe is not None:
                for match in batch:
                    observe(match)

    assert model_version is not None
    return _assemble_run(
        run_key=run_key,
        model_version=model_version,
        fold_scheme=(
            FOLD_SCHEME_ACROSS_SEASONS
            if folds[0].key.startswith("season-")
            else FOLD_SCHEME_WITHIN_SEASON
        ),
        fold_config=config.to_payload(),
        fold_keys=fold_keys,
        predictions=predictions,
        skipped=skipped,
        notes=notes,
        created_at=created_at,
        feature_set_version=feature_set_version,
        ratings_model_version=ratings_model_version,
    )


def calibrate_run(
    base_run: BacktestRun,
    *,
    run_key: str,
    notes: str | None = None,
    created_at: datetime | None = None,
) -> BacktestRun:
    """Walk-forward isotonic calibration of an existing run's predictions.

    Fold ``k`` is calibrated with a mapping fit only on the base model's
    predictions from folds strictly earlier than ``k``. Folds without enough
    earlier history are excluded (counted as skipped).
    """
    ordered = sorted(
        base_run.predictions,
        key=lambda record: (
            record.fold_index,
            record.scheduled_start_at,
            record.match_id,
        ),
    )
    fold_indices = sorted({record.fold_index for record in ordered})
    calibrated: list[PredictionRecord] = []
    skipped = 0
    for fold_index in fold_indices:
        history = [
            record for record in ordered if record.fold_index < fold_index
        ]
        current = [
            record for record in ordered if record.fold_index == fold_index
        ]
        calibrator = fit_binary_calibrator(
            [record.prob_a for record in history],
            [record.outcome_a for record in history],
        )
        if calibrator is None:
            skipped += len(current)
            continue
        for record in current:
            calibrated.append(
                PredictionRecord(
                    fold_key=record.fold_key,
                    fold_index=record.fold_index,
                    season=record.season,
                    match_id=record.match_id,
                    scheduled_start_at=record.scheduled_start_at,
                    prob_a=calibrator.apply(record.prob_a),
                    outcome_a=record.outcome_a,
                )
            )
    if not calibrated:
        raise ValueError("no fold had enough earlier predictions to calibrate")
    fold_keys = list(dict.fromkeys(record.fold_key for record in ordered))
    return _assemble_run(
        run_key=run_key,
        model_version=f"{base_run.model_version}+isotonic-v1",
        fold_scheme=base_run.fold_scheme,
        fold_config=base_run.fold_config,
        fold_keys=fold_keys,
        predictions=calibrated,
        skipped=base_run.skipped_matches + skipped,
        notes=notes,
        created_at=created_at,
        feature_set_version=base_run.feature_set_version,
        ratings_model_version=base_run.ratings_model_version,
        extra_metrics={"calibration": "binary isotonic, earlier folds only"},
    )


def _assemble_run(
    *,
    run_key: str,
    model_version: str,
    fold_scheme: str,
    fold_config: dict[str, object],
    fold_keys: Sequence[str],
    predictions: list[PredictionRecord],
    skipped: int,
    notes: str | None,
    created_at: datetime | None,
    feature_set_version: str | None = None,
    ratings_model_version: str | None = None,
    extra_metrics: dict[str, object] | None = None,
) -> BacktestRun:
    probs = [record.prob_a for record in predictions]
    outcomes = [record.outcome_a for record in predictions]
    per_fold = {
        key: summarize(
            [r.prob_a for r in predictions if r.fold_key == key],
            [r.outcome_a for r in predictions if r.fold_key == key],
        )
        for key in fold_keys
        if any(r.fold_key == key for r in predictions)
    }
    per_season = {
        str(season): summarize(
            [r.prob_a for r in predictions if r.season == season],
            [r.outcome_a for r in predictions if r.season == season],
        )
        for season in sorted({record.season for record in predictions})
    }
    return BacktestRun(
        run_key=run_key,
        model_version=model_version,
        fold_scheme=fold_scheme,
        fold_config=dict(fold_config),
        aggregate=summarize(probs, outcomes),
        per_fold=per_fold,
        per_season=per_season,
        reliability=reliability_table(probs, outcomes),
        ece=expected_calibration_error(probs, outcomes),
        predictions=tuple(predictions),
        skipped_matches=skipped,
        notes=notes,
        created_at=created_at or datetime.now(timezone.utc),
        feature_set_version=feature_set_version,
        ratings_model_version=ratings_model_version,
        extra_metrics=dict(extra_metrics or {}),
    )


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
