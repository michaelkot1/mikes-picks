"""Fit 1X2 models on finished history and score upcoming pre-kickoff matches.

Leakage rules:
* Fit uses finished matches only (scores known).
* Targets are unfinished matches with kickoff strictly after ``as_of``.
* ``predicted_at`` is always strictly before kickoff.
* Optional isotonic calibration is fit on a chronological holdout of finished
  matches (earlier train → later calibrate), never on upcoming fixtures.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Literal, Sequence

from features.builder import MatchRecord
from models.base import Probabilities, match_outcome_index
from models.calibration import OutcomeCalibrator, fit_outcome_calibrator
from models.elo import EloModel
from models.poisson import PoissonModel
from signals.models import Prediction

ModelName = Literal["poisson", "elo"]

CALIBRATION_HOLD_FRACTION = 0.2
MIN_FINISHED_FOR_FIT = 30
_PREDICT_EPSILON = timedelta(seconds=1)


@dataclass(frozen=True)
class PredictResult:
    model_name: ModelName
    model_version: str
    finished_train: int
    upcoming_scored: int
    skipped_no_prob: int
    calibrated: bool
    predictions: list[Prediction]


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
