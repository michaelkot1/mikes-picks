"""Rank / ranking-points baseline for binary tennis match winner (T3-2)."""

from __future__ import annotations

from datetime import date
from typing import Iterable, Mapping, Sequence

from tennis.features.builder import RankingRecord, TennisMatchRecord
from tennis.models.base import validate_probability

# Elo-style scale for rank gaps (lower rank number = stronger).
DEFAULT_RANK_SCALE = 100.0


class RankBaselineModel:
    """P(A wins) from ranking points when both available, else rank gap.

    Rankings are point-in-time: only rows with ``as_of_date`` strictly before
    the match calendar date are used. Missing both sides → skip (``None``).
    """

    def __init__(
        self,
        rankings: Iterable[RankingRecord] = (),
        *,
        rank_scale: float = DEFAULT_RANK_SCALE,
    ) -> None:
        self.model_version = "tennis-rank-baseline-v1"
        self._rank_scale = rank_scale
        self._by_player = _index_rankings(rankings)

    def fit(self, train: Sequence[TennisMatchRecord]) -> None:
        del train

    def predict_proba(self, match: TennisMatchRecord) -> float | None:
        before = match.scheduled_start_at.date()
        a_row = _latest(self._by_player.get(match.player_a_id, []), before)
        b_row = _latest(self._by_player.get(match.player_b_id, []), before)
        if a_row is None or b_row is None:
            return None
        a_points = a_row.points
        b_points = b_row.points
        if (
            a_points is not None
            and b_points is not None
            and a_points > 0
            and b_points > 0
        ):
            return validate_probability(a_points / (a_points + b_points))
        # Lower rank number is better → larger (rank_b - rank_a) favors A.
        difference = (b_row.rank - a_row.rank) / self._rank_scale
        return validate_probability(1.0 / (1.0 + 10.0 ** (-difference)))


def _index_rankings(
    rankings: Iterable[RankingRecord],
) -> dict[str, list[RankingRecord]]:
    indexed: dict[str, list[RankingRecord]] = {}
    for row in rankings:
        indexed.setdefault(row.player_id, []).append(row)
    for player_id, rows in indexed.items():
        indexed[player_id] = sorted(rows, key=lambda r: (r.as_of_date, r.rank))
    return indexed


def _latest(
    rows: Sequence[RankingRecord], before: date
) -> RankingRecord | None:
    eligible = [row for row in rows if row.as_of_date < before]
    return eligible[-1] if eligible else None
