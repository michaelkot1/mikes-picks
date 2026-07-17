"""Kalshi market layer: client, discovery, mapping, snapshots, implied odds."""

from markets.discovery import DiscoveredMarket, discover_mls_markets
from markets.implied import (
    break_even_yes_probability,
    combine_1x2,
    kalshi_taker_fee,
    snapshot_implied_yes,
)
from markets.kalshi import (
    KalshiClient,
    KalshiError,
    KalshiHistoricalClient,
    sign_request,
)
from markets.mapping import MatchRow, TeamAlias, resolve_contract_outcome, resolve_market, resolve_markets
from markets.models import (
    ContractOutcome,
    MarketMatchMapping,
    MarketSnapshot,
    latest_snapshot_before,
    snapshots_strictly_before,
)
from markets.repository import MarketRepository

__all__ = [
    "ContractOutcome",
    "DiscoveredMarket",
    "KalshiClient",
    "KalshiError",
    "KalshiHistoricalClient",
    "MarketMatchMapping",
    "MarketRepository",
    "MarketSnapshot",
    "MatchRow",
    "TeamAlias",
    "break_even_yes_probability",
    "combine_1x2",
    "discover_mls_markets",
    "kalshi_taker_fee",
    "latest_snapshot_before",
    "resolve_contract_outcome",
    "resolve_market",
    "resolve_markets",
    "sign_request",
    "snapshot_implied_yes",
    "snapshots_strictly_before",
]
