"""Shared 1X2 prediction contract for baseline match-outcome models.

Every model predicts a probability vector over (home win, draw, away win)
that sums to one. ``predict_1x2`` may return ``None`` to signal that the
model cannot price this match (e.g. the market-implied baseline before M4
snapshot data exists); the backtest harness counts such matches as skipped
instead of failing.
"""

from __future__ import annotations

from typing import Protocol, Sequence, runtime_checkable

from features.builder import MatchRecord

OUTCOMES = ("home", "draw", "away")
HOME, DRAW, AWAY = 0, 1, 2

Probabilities = tuple[float, float, float]

_PROBABILITY_TOLERANCE = 1e-6


@runtime_checkable
class OutcomeModel(Protocol):
    """A 1X2 model fit on a train fold, then queried per match."""

    model_version: str

    def fit(self, train: Sequence[MatchRecord]) -> None: ...

    def predict_1x2(self, match: MatchRecord) -> Probabilities | None: ...


class SequentialOutcomeModel(OutcomeModel, Protocol):
    """Optional extension: models that update on results as they finish.

    The harness calls ``observe`` only after every prediction for the same
    kickoff batch has been made, so a result can never inform a prediction
    for a simultaneous or earlier match.
    """

    def observe(self, match: MatchRecord) -> None: ...


def match_outcome_index(match: MatchRecord) -> int:
    """0 = home win, 1 = draw, 2 = away win. Requires a finished match."""
    if not match.is_finished:
        raise ValueError(f"match {match.id} is not finished")
    assert match.home_score is not None and match.away_score is not None
    if match.home_score > match.away_score:
        return HOME
    if match.home_score == match.away_score:
        return DRAW
    return AWAY


def validate_probabilities(probs: Probabilities) -> Probabilities:
    """Reject invalid vectors, then renormalize away float drift exactly."""
    if len(probs) != 3 or any(p < 0.0 for p in probs):
        raise ValueError(f"invalid 1X2 probability vector {probs!r}")
    total = sum(probs)
    if abs(total - 1.0) > _PROBABILITY_TOLERANCE:
        raise ValueError(f"1X2 probabilities must sum to 1, got {total!r}")
    return (probs[0] / total, probs[1] / total, probs[2] / total)
