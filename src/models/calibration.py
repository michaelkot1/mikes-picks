"""Walk-forward isotonic calibration of 1X2 probability vectors.

Multiclass strategy (documented choice): fit one isotonic regression per
outcome (one-vs-rest on the predicted probability of that outcome), map each
component through its calibrator, then renormalize the vector to sum to one.
Isotonic was chosen over Platt because it makes no parametric assumption
about the miscalibration shape; a floor keeps every calibrated component
strictly positive so log loss stays finite.

Calibrators must be fit only on predictions from strictly earlier folds —
``backtest.harness.calibrate_run`` enforces that ordering.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from sklearn.isotonic import IsotonicRegression

from models.base import Probabilities, validate_probabilities

MIN_TRAINING_PREDICTIONS = 20
_PROBABILITY_FLOOR = 1e-4


@dataclass(frozen=True)
class OutcomeCalibrator:
    """Per-outcome isotonic maps built from earlier-fold predictions."""

    calibrators: tuple[IsotonicRegression, IsotonicRegression, IsotonicRegression]

    def apply(self, probs: Probabilities) -> Probabilities:
        raw = [
            max(
                float(calibrator.predict([probs[index]])[0]),
                _PROBABILITY_FLOOR,
            )
            for index, calibrator in enumerate(self.calibrators)
        ]
        total = sum(raw)
        return validate_probabilities(
            (raw[0] / total, raw[1] / total, raw[2] / total)
        )


def fit_outcome_calibrator(
    predictions: Sequence[Probabilities],
    outcome_indices: Sequence[int],
) -> OutcomeCalibrator | None:
    """Fit per-class isotonic maps; None when history is too thin to fit."""
    if len(predictions) != len(outcome_indices):
        raise ValueError("predictions and outcomes must align")
    if len(predictions) < MIN_TRAINING_PREDICTIONS:
        return None
    calibrators = []
    for outcome in range(3):
        model = IsotonicRegression(
            y_min=0.0, y_max=1.0, out_of_bounds="clip"
        )
        model.fit(
            [probs[outcome] for probs in predictions],
            [1.0 if index == outcome else 0.0 for index in outcome_indices],
        )
        calibrators.append(model)
    return OutcomeCalibrator(calibrators=(calibrators[0], calibrators[1], calibrators[2]))
