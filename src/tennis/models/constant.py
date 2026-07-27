"""Constant-probability dummy model for harness metric verification."""

from __future__ import annotations

from typing import Sequence

from tennis.features.builder import TennisMatchRecord
from tennis.models.base import validate_probability


class ConstantProbabilityModel:
    """Always predicts a fixed P(player A wins); ignores fit data."""

    def __init__(self, prob_a: float = 0.5) -> None:
        self.model_version = "tennis-constant-v1"
        self._prob_a = validate_probability(prob_a)

    def fit(self, train: Sequence[TennisMatchRecord]) -> None:
        del train

    def predict_proba(self, match: TennisMatchRecord) -> float | None:
        del match
        return self._prob_a
