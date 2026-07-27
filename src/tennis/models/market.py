"""Market-implied baseline stub (T3-7) — active once T-M4 snapshots exist."""

from __future__ import annotations

from typing import Mapping, Sequence

from tennis.features.builder import TennisMatchRecord
from tennis.models.base import validate_probability


class MarketImpliedModel:
    """Fee-adjusted Kalshi mid → P(player A wins).

    Construct with a ``match_id → p_a`` map from pre-start snapshots via
    ``tennis.markets.implied.binary_implied_player_a_wins``. Without
    snapshots every prediction returns ``None`` so the harness skips cleanly.
    """

    skip_reason = "no Kalshi tennis snapshot for match"

    def __init__(
        self,
        implied_by_match: Mapping[str, float] | None = None,
    ) -> None:
        self.model_version = "tennis-market-implied-v1"
        self._implied = dict(implied_by_match or {})

    def fit(self, train: Sequence[TennisMatchRecord]) -> None:
        del train

    def predict_proba(self, match: TennisMatchRecord) -> float | None:
        prob = self._implied.get(match.id)
        if prob is None:
            return None
        return validate_probability(float(prob))
