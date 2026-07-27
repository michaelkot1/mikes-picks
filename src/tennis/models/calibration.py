"""Walk-forward isotonic calibration of binary P(player A wins).

Calibrators must be fit only on predictions from strictly earlier folds —
``tennis.backtest.harness.calibrate_run`` enforces that ordering.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Sequence

from sklearn.isotonic import IsotonicRegression

from tennis.models.base import validate_probability

MIN_TRAINING_PREDICTIONS = 20
_PROBABILITY_FLOOR = 1e-4


@dataclass(frozen=True)
class BinaryCalibrator:
    """Isotonic map built from earlier-fold predictions."""

    calibrator: IsotonicRegression

    def apply(self, prob_a: float) -> float:
        raw = float(self.calibrator.predict([prob_a])[0])
        return validate_probability(max(raw, _PROBABILITY_FLOOR))


def fit_binary_calibrator(
    predictions: Sequence[float],
    outcomes: Sequence[int],
) -> BinaryCalibrator | None:
    """Fit isotonic map; None when history is too thin to fit."""
    if len(predictions) != len(outcomes):
        raise ValueError("predictions and outcomes must align")
    if len(predictions) < MIN_TRAINING_PREDICTIONS:
        return None
    model = IsotonicRegression(y_min=0.0, y_max=1.0, out_of_bounds="clip")
    model.fit(list(predictions), [float(y) for y in outcomes])
    return BinaryCalibrator(calibrator=model)
