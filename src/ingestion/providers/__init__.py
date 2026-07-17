"""Soccer history provider adapters."""

from ingestion.providers.base import SoccerHistoryProvider
from ingestion.providers.bzzoiro import BzzoiroProvider

__all__ = ["BzzoiroProvider", "SoccerHistoryProvider"]
