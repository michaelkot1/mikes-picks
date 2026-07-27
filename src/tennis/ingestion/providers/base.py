"""Provider adapter protocol for tennis history APIs."""

from __future__ import annotations

from datetime import date
from typing import Protocol

from tennis.ingestion.models import NormalizedRanking, NormalizedTennisMatch


class TennisHistoryProvider(Protocol):
    """Fetch and normalize tennis fixtures / rankings."""

    name: str

    def fetch_matches(
        self,
        *,
        date_start: date,
        date_stop: date,
    ) -> list[NormalizedTennisMatch]:
        """Return normalized Kalshi-relevant singles fixtures in the date window."""
        ...

    def fetch_rankings(self, *, tour: str) -> list[NormalizedRanking]:
        """Return current official rankings for ATP or WTA."""
        ...
