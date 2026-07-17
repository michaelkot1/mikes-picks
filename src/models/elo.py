"""Self-contained Elo model with home advantage mapped to 1X2 probabilities.

This is deliberately independent from the persisted ``elo-state-v1`` ratings in
``src/features`` so K and the home bonus can be tuned per train fold instead of
being locked to M2's untuned constants.

Rating-to-probability mapping (documented choice, kept simple):

* ``E = 1 / (1 + 10 ** ((R_away - R_home - home_advantage) / 400))`` is the
  standard Elo expectation that the home side beats the away side.
* The draw probability is the smoothed draw frequency of the train fold,
  treated as constant: ``p_draw = d``; the remaining mass splits by ``E``:
  ``p_home = E * (1 - d)``, ``p_away = (1 - E) * (1 - d)``.

Hyperparameters (K, home advantage) are chosen inside ``fit`` via a grid
search on a chronological split of the train fold only (first 70% warms the
ratings, last 30% is scored sequentially) — the eval fold is never touched.
"""

from __future__ import annotations

import math
from typing import Sequence

from features.builder import MatchRecord
from models.base import (
    Probabilities,
    match_outcome_index,
    validate_probabilities,
)

DEFAULT_K_GRID = (10.0, 20.0, 32.0)
DEFAULT_HOME_GRID = (40.0, 80.0, 120.0)
FALLBACK_K = 20.0
FALLBACK_HOME_ADVANTAGE = 80.0
SEARCH_TRAIN_FRACTION = 0.7
MIN_SEARCH_VALIDATION_MATCHES = 10
_LOG_EPS = 1e-15


class EloModel:
    def __init__(
        self,
        *,
        k_factor: float | None = None,
        home_advantage: float | None = None,
        initial_rating: float = 1500.0,
        k_grid: Sequence[float] = DEFAULT_K_GRID,
        home_grid: Sequence[float] = DEFAULT_HOME_GRID,
        draw_alpha: float = 1.0,
    ) -> None:
        self.model_version = "elo-1x2-v1"
        self._fixed_k = k_factor
        self._fixed_home = home_advantage
        self._initial_rating = initial_rating
        self._k_grid = tuple(k_grid)
        self._home_grid = tuple(home_grid)
        self._draw_alpha = draw_alpha
        self._k: float | None = None
        self._home: float | None = None
        self._draw_rate = 1.0 / 3.0
        self._ratings: dict[str, float] = {}

    @property
    def fitted_parameters(self) -> tuple[float, float]:
        if self._k is None or self._home is None:
            raise RuntimeError("fit() must be called before reading parameters")
        return (self._k, self._home)

    def fit(self, train: Sequence[MatchRecord]) -> None:
        finished = _finished_chronological(train)
        self._draw_rate = self._smoothed_draw_rate(finished)
        if self._fixed_k is not None and self._fixed_home is not None:
            self._k, self._home = self._fixed_k, self._fixed_home
        else:
            self._k, self._home = self._search(finished)
        self._ratings = {}
        for match in finished:
            self._update(match)

    def predict_1x2(self, match: MatchRecord) -> Probabilities | None:
        if self._k is None or self._home is None:
            raise RuntimeError("fit() must be called before predict_1x2()")
        expected_home = self._expected_home(
            self._ratings, match, home_advantage=self._home
        )
        draw = self._draw_rate
        return validate_probabilities(
            (
                expected_home * (1.0 - draw),
                draw,
                (1.0 - expected_home) * (1.0 - draw),
            )
        )

    def observe(self, match: MatchRecord) -> None:
        """Update ratings once a result is final (called post-prediction)."""
        if self._k is None or self._home is None:
            raise RuntimeError("fit() must be called before observe()")
        if match.is_finished:
            self._update(match)

    def _search(self, finished: list[MatchRecord]) -> tuple[float, float]:
        split = int(len(finished) * SEARCH_TRAIN_FRACTION)
        warmup, validation = finished[:split], finished[split:]
        if len(validation) < MIN_SEARCH_VALIDATION_MATCHES:
            return (
                self._fixed_k if self._fixed_k is not None else FALLBACK_K,
                self._fixed_home
                if self._fixed_home is not None
                else FALLBACK_HOME_ADVANTAGE,
            )
        draw_rate = self._smoothed_draw_rate(warmup)
        k_candidates = (
            (self._fixed_k,) if self._fixed_k is not None else self._k_grid
        )
        home_candidates = (
            (self._fixed_home,) if self._fixed_home is not None else self._home_grid
        )
        best: tuple[float, float, float] | None = None
        for k in k_candidates:
            for home in home_candidates:
                assert k is not None and home is not None
                loss = self._sequential_log_loss(
                    warmup, validation, k=k, home=home, draw_rate=draw_rate
                )
                candidate = (loss, k, home)
                if best is None or candidate < best:
                    best = candidate
        assert best is not None
        return (best[1], best[2])

    def _sequential_log_loss(
        self,
        warmup: list[MatchRecord],
        validation: list[MatchRecord],
        *,
        k: float,
        home: float,
        draw_rate: float,
    ) -> float:
        ratings: dict[str, float] = {}
        for match in warmup:
            self._apply_update(ratings, match, k=k, home=home)
        total = 0.0
        for match in validation:
            expected_home = self._expected_home(ratings, match, home_advantage=home)
            probs = (
                expected_home * (1.0 - draw_rate),
                draw_rate,
                (1.0 - expected_home) * (1.0 - draw_rate),
            )
            total -= math.log(max(probs[match_outcome_index(match)], _LOG_EPS))
            self._apply_update(ratings, match, k=k, home=home)
        return total / len(validation)

    def _update(self, match: MatchRecord) -> None:
        assert self._k is not None and self._home is not None
        self._apply_update(self._ratings, match, k=self._k, home=self._home)

    def _apply_update(
        self,
        ratings: dict[str, float],
        match: MatchRecord,
        *,
        k: float,
        home: float,
    ) -> None:
        # A team never plays two matches at the same kickoff, so sequential
        # (kickoff, id)-ordered updates equal the batch-snapshot update in M2.
        assert match.home_score is not None and match.away_score is not None
        expected_home = self._expected_home(ratings, match, home_advantage=home)
        actual_home = (1.0, 0.5, 0.0)[match_outcome_index(match)]
        change = k * (actual_home - expected_home)
        ratings[match.home_team_id] = self._rating(ratings, match.home_team_id) + change
        ratings[match.away_team_id] = self._rating(ratings, match.away_team_id) - change

    def _expected_home(
        self,
        ratings: dict[str, float],
        match: MatchRecord,
        *,
        home_advantage: float,
    ) -> float:
        difference = (
            self._rating(ratings, match.away_team_id)
            - self._rating(ratings, match.home_team_id)
            - home_advantage
        )
        return 1.0 / (1.0 + 10.0 ** (difference / 400.0))

    def _rating(self, ratings: dict[str, float], team_id: str) -> float:
        return ratings.get(team_id, self._initial_rating)

    def _smoothed_draw_rate(self, finished: list[MatchRecord]) -> float:
        draws = sum(1 for match in finished if match_outcome_index(match) == 1)
        return (draws + self._draw_alpha) / (len(finished) + 3.0 * self._draw_alpha)


def _finished_chronological(matches: Sequence[MatchRecord]) -> list[MatchRecord]:
    return sorted(
        (match for match in matches if match.is_finished),
        key=lambda match: (match.kickoff_at, match.id),
    )
