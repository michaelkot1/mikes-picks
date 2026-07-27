"""Shared binary match-winner contract for tennis models (no draw / 1X2).

Every model predicts ``P(player_a wins)`` in ``[0, 1]``. ``predict_proba`` may
return ``None`` to skip a match (e.g. market baseline before T-M4 snapshots);
the harness counts those as skipped instead of failing.
"""

from __future__ import annotations

from typing import Protocol, Sequence, runtime_checkable

from tennis.features.builder import TennisMatchRecord

_PROBABILITY_TOLERANCE = 1e-9


@runtime_checkable
class BinaryMatchModel(Protocol):
    """A binary model fit on a train fold, then queried per match."""

    model_version: str

    def fit(self, train: Sequence[TennisMatchRecord]) -> None: ...

    def predict_proba(self, match: TennisMatchRecord) -> float | None: ...


class SequentialBinaryModel(BinaryMatchModel, Protocol):
    """Optional extension: models that update on results as they finish.

    The harness calls ``observe`` only after every prediction for the same
    start-time batch has been made, so a result can never inform a prediction
    for a simultaneous or earlier match.
    """

    def observe(self, match: TennisMatchRecord) -> None: ...


def match_player_a_won(match: TennisMatchRecord) -> int:
    """1 if player A won, 0 if player B won. Requires a finished match."""
    if not match.is_finished:
        raise ValueError(f"match {match.id} is not finished")
    if match.winner_player_id is None:
        raise ValueError(f"match {match.id} has no winner_player_id")
    if match.winner_player_id == match.player_a_id:
        return 1
    if match.winner_player_id == match.player_b_id:
        return 0
    raise ValueError(
        f"match {match.id} winner {match.winner_player_id!r} is not a participant"
    )


def validate_probability(p: float) -> float:
    """Reject invalid scalars; clamp tiny float drift into (0, 1)."""
    if p < 0.0 or p > 1.0:
        raise ValueError(f"invalid win probability {p!r}")
    if p == 0.0:
        return _PROBABILITY_TOLERANCE
    if p == 1.0:
        return 1.0 - _PROBABILITY_TOLERANCE
    return float(p)
