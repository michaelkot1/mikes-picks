"""Sequential tennis Elo predictors: career, surface, and WElo (T3-3…T3-5).

Ratings warm on the train fold, then update via ``observe`` only after the
harness has predicted every match in a same-start batch — the match being
predicted never informs its own rating.
"""

from __future__ import annotations

from typing import Sequence

from tennis.features.builder import TennisMatchRecord
from tennis.features.ratings import (
    CAREER_MODEL_VERSION,
    SURFACE_MODEL_VERSION,
    WELO_MODEL_VERSION,
    EloConfig,
    elo_win_probability,
    normalize_surface,
    scoreline_actual_a,
)
from tennis.models.base import validate_probability


class CareerEloModel:
    """Career Elo → P(player A wins); no home advantage."""

    def __init__(self, *, config: EloConfig | None = None) -> None:
        self._config = config or EloConfig.career()
        self.model_version = self._config.model_version
        self._ratings: dict[str, float] = {}

    def fit(self, train: Sequence[TennisMatchRecord]) -> None:
        self._ratings = {}
        for match in _finished_chronological(train):
            self._update(match)

    def predict_proba(self, match: TennisMatchRecord) -> float | None:
        a_key = self._key(match.player_a_id, match.surface)
        b_key = self._key(match.player_b_id, match.surface)
        return validate_probability(
            elo_win_probability(
                self._ratings.get(a_key, self._config.initial_rating),
                self._ratings.get(b_key, self._config.initial_rating),
            )
        )

    def observe(self, match: TennisMatchRecord) -> None:
        if match.counts_for_strength:
            self._update(match)

    def _update(self, match: TennisMatchRecord) -> None:
        if not match.counts_for_strength:
            return
        a_key = self._key(match.player_a_id, match.surface)
        b_key = self._key(match.player_b_id, match.surface)
        ra = self._ratings.get(a_key, self._config.initial_rating)
        rb = self._ratings.get(b_key, self._config.initial_rating)
        expected_a = elo_win_probability(ra, rb)
        actual_a = self._actual_a(match)
        change = self._config.k_factor * (actual_a - expected_a)
        self._ratings[a_key] = ra + change
        self._ratings[b_key] = rb - change

    def _actual_a(self, match: TennisMatchRecord) -> float:
        if self._config.scoreline_weighted:
            weighted = scoreline_actual_a(match)
            if weighted is not None:
                return weighted
        return 1.0 if match.winner_player_id == match.player_a_id else 0.0

    def _key(self, player_id: str, surface: str | None) -> str:
        if not self._config.by_surface:
            return player_id
        return f"{player_id}|{normalize_surface(surface)}"


class SurfaceEloModel(CareerEloModel):
    """Surface-stratified Elo (hard / clay / grass / …)."""

    def __init__(self, *, k_factor: float = 32.0) -> None:
        super().__init__(config=EloConfig.surface(k_factor=k_factor))
        assert self.model_version == SURFACE_MODEL_VERSION


class WEloModel(CareerEloModel):
    """Scoreline-weighted Elo (Angelini-style set-fraction actual)."""

    def __init__(self, *, k_factor: float = 32.0) -> None:
        super().__init__(config=EloConfig.welo(k_factor=k_factor))
        assert self.model_version == WELO_MODEL_VERSION


def _finished_chronological(
    matches: Sequence[TennisMatchRecord],
) -> list[TennisMatchRecord]:
    return sorted(
        (match for match in matches if match.is_finished),
        key=lambda match: (match.scheduled_start_at, match.id),
    )


# Re-export for callers that want the career version string explicitly.
__all__ = [
    "CareerEloModel",
    "SurfaceEloModel",
    "WEloModel",
    "CAREER_MODEL_VERSION",
]
