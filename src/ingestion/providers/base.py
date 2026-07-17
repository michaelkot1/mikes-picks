"""Provider adapter protocol for soccer history APIs."""

from __future__ import annotations

from typing import Protocol

from ingestion.models import NormalizedMatch


class SoccerHistoryProvider(Protocol):
    """Fetch and normalize fixtures for one or more seasons."""

    name: str

    def fetch_fixtures(self, seasons: list[int]) -> list[NormalizedMatch]:
        """Return normalized fixtures for the requested seasons."""
        ...
