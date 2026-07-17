"""Naive baselines: historical outcome frequencies and market-implied 1X2."""

from __future__ import annotations

from typing import Mapping, Sequence

from features.builder import MatchRecord
from models.base import Probabilities, match_outcome_index, validate_probabilities


class NaiveFrequencyModel:
    """Predicts the train-fold home/draw/away frequencies for every match.

    Laplace smoothing (``alpha`` pseudo-counts per outcome) keeps log loss
    finite when an outcome never occurs in a small train fold. Frequencies
    come from the train fold only — eval results never update them.
    """

    def __init__(self, *, alpha: float = 1.0) -> None:
        if alpha <= 0.0:
            raise ValueError("alpha must be positive to keep log loss finite")
        self.model_version = "naive-frequency-v1"
        self._alpha = alpha
        self._probabilities: Probabilities | None = None

    def fit(self, train: Sequence[MatchRecord]) -> None:
        counts = [0, 0, 0]
        for match in train:
            if match.is_finished:
                counts[match_outcome_index(match)] += 1
        total = sum(counts) + 3.0 * self._alpha
        self._probabilities = (
            (counts[0] + self._alpha) / total,
            (counts[1] + self._alpha) / total,
            (counts[2] + self._alpha) / total,
        )

    def predict_1x2(self, match: MatchRecord) -> Probabilities | None:
        if self._probabilities is None:
            raise RuntimeError("fit() must be called before predict_1x2()")
        return self._probabilities


class MarketImpliedModel:
    """Fee-adjusted market-implied 1X2 baseline (M5 wiring of M4-5 helpers).

    Construct with a ``match_id → (p_home, p_draw, p_away)`` map built from
    pre-kickoff snapshots via ``markets.implied.combine_1x2``. Matches without
    a complete mapped 1X2 quote vector are skipped (``None``).
    """

    skip_reason = "no fee-adjusted 1X2 market vector for match"

    def __init__(
        self,
        implied_by_match: Mapping[str, Probabilities] | None = None,
    ) -> None:
        self.model_version = "market-implied-fee-adjusted-v1"
        self._implied = dict(implied_by_match or {})

    def fit(self, train: Sequence[MatchRecord]) -> None:
        del train

    def predict_1x2(self, match: MatchRecord) -> Probabilities | None:
        probs = self._implied.get(match.id)
        if probs is None:
            return None
        return validate_probabilities(probs)
