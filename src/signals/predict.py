"""Fit 1X2 models on finished history and score pre-kickoff targets.

Leakage rules:
* Fit uses finished matches only (scores known).
* Upcoming targets are unfinished matches with kickoff strictly after ``as_of``.
* Archive targets use walk-forward folds (train on strictly earlier finished
  matches only) so paper can score settled mapped fixtures chronologically.
* ``predicted_at`` is always strictly before kickoff.
* Optional isotonic calibration is fit on a chronological holdout / earlier
  folds, never on the row being scored.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal, Sequence

from backtest.harness import FoldConfig, calibrate_run, generate_folds, run_backtest
from features.builder import MatchRecord
from models.base import Probabilities, match_outcome_index
from models.calibration import OutcomeCalibrator, fit_outcome_calibrator
from models.elo import EloModel
from models.poisson import PoissonModel
from signals.models import Prediction

ModelName = Literal["poisson", "elo"]
PredictTargets = Literal["upcoming", "archive"]

CALIBRATION_HOLD_FRACTION = 0.2
MIN_FINISHED_FOR_FIT = 30
_PREDICT_EPSILON = timedelta(seconds=1)
# Default paper lead time: align with archive candle lookback so pre-kickoff
# quotes can fire entries after a chronology-safe predicted_at.
_ARCHIVE_PREDICT_LEAD = timedelta(hours=168)


@dataclass(frozen=True)
class PredictResult:
    model_name: ModelName
    model_version: str
    finished_train: int
    upcoming_scored: int
    skipped_no_prob: int
    calibrated: bool
    predictions: list[Prediction]
    targets: PredictTargets = "upcoming"
    archive_scored: int = 0
    fold_scheme: str | None = None


def build_model(model_name: ModelName) -> EloModel | PoissonModel:
    if model_name == "elo":
        return EloModel()
    if model_name == "poisson":
        return PoissonModel()
    raise ValueError(f"unknown model {model_name!r}")


def select_upcoming(
    matches: Sequence[MatchRecord],
    *,
    as_of: datetime,
) -> list[MatchRecord]:
    """Unfinished matches with kickoff strictly after ``as_of`` (pre-kickoff)."""
    return sorted(
        (
            match
            for match in matches
            if (not match.is_finished) and match.kickoff_at > as_of
        ),
        key=lambda match: (match.kickoff_at, match.id),
    )


def fit_and_score(
    matches: Sequence[MatchRecord],
    *,
    model_name: ModelName = "poisson",
    as_of: datetime | None = None,
    uncertainty_margin: float = 0.02,
    calibrate: bool = True,
    model_version: str | None = None,
    source_run_key: str | None = None,
) -> PredictResult:
    """Fit on finished history; score upcoming unfinished pre-kickoff matches."""
    now = as_of or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    finished = sorted(
        (match for match in matches if match.is_finished),
        key=lambda match: (match.kickoff_at, match.id),
    )
    if len(finished) < MIN_FINISHED_FOR_FIT:
        raise ValueError(
            f"need at least {MIN_FINISHED_FOR_FIT} finished matches to fit, "
            f"got {len(finished)}"
        )

    upcoming = select_upcoming(matches, as_of=now)
    model = build_model(model_name)
    calibrator = _fit_calibrator(model_name, finished) if calibrate else None

    # Final fit on all finished history (chronology-respecting; no future rows).
    model.fit(finished)
    version = model_version or _default_version(model.model_version, calibrated=calibrator is not None)

    predictions: list[Prediction] = []
    skipped = 0
    for match in upcoming:
        probs = model.predict_1x2(match)
        if probs is None:
            skipped += 1
            continue
        if calibrator is not None:
            probs = calibrator.apply(probs)
        predicted_at = min(now, match.kickoff_at - _PREDICT_EPSILON)
        if predicted_at >= match.kickoff_at:
            skipped += 1
            continue
        predictions.append(
            Prediction(
                match_id=match.id,
                model_version=version,
                predicted_at=predicted_at,
                kickoff_at=match.kickoff_at,
                p_home=probs[0],
                p_draw=probs[1],
                p_away=probs[2],
                uncertainty_home=uncertainty_margin,
                uncertainty_draw=uncertainty_margin,
                uncertainty_away=uncertainty_margin,
                feature_set_version="pregame-v1",
                source_run_key=source_run_key,
            )
        )

    return PredictResult(
        model_name=model_name,
        model_version=version,
        finished_train=len(finished),
        upcoming_scored=len(predictions),
        skipped_no_prob=skipped,
        calibrated=calibrator is not None,
        predictions=predictions,
        targets="upcoming",
        archive_scored=0,
        fold_scheme=None,
    )


def fit_and_score_walk_forward(
    matches: Sequence[MatchRecord],
    *,
    model_name: ModelName = "poisson",
    target_match_ids: set[str] | None = None,
    uncertainty_margin: float = 0.02,
    calibrate: bool = True,
    model_version: str | None = None,
    source_run_key: str | None = None,
    fold_config: FoldConfig | None = None,
) -> PredictResult:
    """Walk-forward score finished matches for settlement-aware paper.

    Uses the M3 rolling-origin harness so each prediction is fit only on
    strictly earlier finished history. When ``target_match_ids`` is set,
    only those match ids are exported (typically mapped settled 1X2).
    """
    finished = sorted(
        (match for match in matches if match.is_finished),
        key=lambda match: (match.kickoff_at, match.id),
    )
    if len(finished) < MIN_FINISHED_FOR_FIT:
        raise ValueError(
            f"need at least {MIN_FINISHED_FOR_FIT} finished matches to fit, "
            f"got {len(finished)}"
        )

    config = fold_config or FoldConfig()
    folds = generate_folds(finished, config=config)
    if not folds:
        raise ValueError("no usable folds: not enough finished matches")
    train_end_by_fold = {
        fold.index: max(match.kickoff_at for match in fold.train)
        for fold in folds
    }
    base_run = run_backtest(
        lambda: build_model(model_name),
        finished,
        run_key=source_run_key or f"signals-archive-{model_name}",
        config=config,
        notes="M6.5 archive walk-forward predictions for paper",
    )
    run = base_run
    calibrated = False
    if calibrate:
        try:
            run = calibrate_run(
                base_run,
                run_key=f"{base_run.run_key}-calibrated",
                notes="walk-forward isotonic on earlier folds only",
            )
            calibrated = True
        except ValueError:
            run = base_run
            calibrated = False

    version = model_version or (
        _default_version(base_run.model_version, calibrated=calibrated)
        if calibrated
        else base_run.model_version
    )

    matches_by_id = {match.id: match for match in finished}
    predictions: list[Prediction] = []
    skipped = run.skipped_matches
    for record in run.predictions:
        if target_match_ids is not None and record.match_id not in target_match_ids:
            continue
        match = matches_by_id.get(record.match_id)
        if match is None:
            skipped += 1
            continue
        train_end = train_end_by_fold.get(record.fold_index)
        if train_end is None:
            skipped += 1
            continue
        # Chronology-safe issue time: after train history, early enough that
        # archived pre-kickoff candles can still trigger paper entries.
        earliest = train_end + _PREDICT_EPSILON
        latest = match.kickoff_at - _PREDICT_EPSILON
        preferred = match.kickoff_at - _ARCHIVE_PREDICT_LEAD
        predicted_at = min(latest, max(earliest, preferred))
        if predicted_at >= match.kickoff_at or predicted_at < earliest:
            skipped += 1
            continue
        p_home, p_draw, p_away = record.probabilities
        predictions.append(
            Prediction(
                match_id=record.match_id,
                model_version=version,
                predicted_at=predicted_at,
                kickoff_at=match.kickoff_at,
                p_home=p_home,
                p_draw=p_draw,
                p_away=p_away,
                uncertainty_home=uncertainty_margin,
                uncertainty_draw=uncertainty_margin,
                uncertainty_away=uncertainty_margin,
                fold_key=record.fold_key,
                fold_index=record.fold_index,
                feature_set_version="pregame-v1",
                source_run_key=source_run_key or run.run_key,
            )
        )

    return PredictResult(
        model_name=model_name,
        model_version=version,
        finished_train=len(finished),
        upcoming_scored=0,
        skipped_no_prob=skipped,
        calibrated=calibrated,
        predictions=predictions,
        targets="archive",
        archive_scored=len(predictions),
        fold_scheme=run.fold_scheme,
    )


def _fit_calibrator(
    model_name: ModelName,
    finished: list[MatchRecord],
) -> OutcomeCalibrator | None:
    """Chronological holdout: fit base on earlier finished, calibrate later."""
    hold = max(1, int(len(finished) * CALIBRATION_HOLD_FRACTION))
    train, holdout = finished[:-hold], finished[-hold:]
    if len(train) < MIN_FINISHED_FOR_FIT or len(holdout) < 20:
        return None
    model = build_model(model_name)
    model.fit(train)
    preds: list[Probabilities] = []
    outcomes: list[int] = []
    for match in holdout:
        probs = model.predict_1x2(match)
        if probs is None:
            continue
        preds.append(probs)
        outcomes.append(match_outcome_index(match))
    return fit_outcome_calibrator(preds, outcomes)


def _default_version(base_version: str, *, calibrated: bool) -> str:
    return f"{base_version}-calibrated" if calibrated else base_version
