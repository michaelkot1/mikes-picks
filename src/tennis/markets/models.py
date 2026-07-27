"""Normalized tennis Kalshi mappings and re-exports of shared snapshot types.

Binary match markets use ``contract_outcome`` of ``player_a`` / ``player_b``
relative to ``tennis_matches.player_a_id`` / ``player_b_id`` — never soccer
home/draw/away.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Literal

from markets.models import MarketSnapshot

MappingStatus = Literal["mapped", "unmapped", "ambiguous"]
TennisContractOutcome = Literal["player_a", "player_b"]

__all__ = [
    "MarketSnapshot",
    "MappingStatus",
    "TennisContractOutcome",
    "TennisMarketMatchMapping",
]


@dataclass(frozen=True)
class TennisMarketMatchMapping:
    market_ticker: str
    mapping_status: MappingStatus
    series_ticker: str | None = None
    match_id: str | None = None
    contract_type: str | None = None
    contract_outcome: TennisContractOutcome | None = None
    candidate_match_ids: tuple[str, ...] = ()
    mapping_note: str | None = None
    is_primary: bool = True

    def __post_init__(self) -> None:
        if (self.mapping_status == "mapped") != (self.match_id is not None):
            raise ValueError("only mapped markets may have exactly one match_id")
        if self.contract_outcome is not None and self.mapping_status != "mapped":
            raise ValueError("contract_outcome requires a mapped market")

    def to_record(self) -> dict[str, object]:
        return {
            "market_ticker": self.market_ticker,
            "series_ticker": self.series_ticker,
            "match_id": self.match_id,
            "mapping_status": self.mapping_status,
            "contract_type": self.contract_type,
            "contract_outcome": self.contract_outcome,
            "candidate_match_ids": list(self.candidate_match_ids),
            "mapping_note": self.mapping_note,
            "updated_at": _iso_utc(datetime.now(timezone.utc)),
        }


def _iso_utc(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("timestamps must be timezone-aware")
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")
