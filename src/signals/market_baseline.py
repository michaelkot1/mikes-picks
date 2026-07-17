"""Build fee-adjusted 1X2 market vectors from mapped pre-kickoff snapshots."""

from __future__ import annotations

from collections import defaultdict
from datetime import datetime
from typing import Iterable, Mapping

from markets.implied import combine_1x2, snapshot_implied_yes
from markets.models import (
    ContractOutcome,
    MarketMatchMapping,
    MarketSnapshot,
    latest_snapshot_before,
)
from models.base import Probabilities


def implied_1x2_for_match(
    *,
    match_id: str,
    kickoff_at: datetime,
    mappings: Iterable[MarketMatchMapping],
    snapshots_by_ticker: Mapping[str, list[MarketSnapshot]],
) -> Probabilities | None:
    """Latest pre-kickoff fee-adjusted 1X2 for one match, or None if incomplete."""
    by_outcome: dict[ContractOutcome, MarketSnapshot] = {}
    for mapping in mappings:
        if mapping.match_id != match_id or mapping.contract_outcome is None:
            continue
        snaps = snapshots_by_ticker.get(mapping.market_ticker, [])
        latest = latest_snapshot_before(snaps, kickoff_at)
        if latest is None:
            continue
        by_outcome[mapping.contract_outcome] = latest

    home_snap = by_outcome.get("home")
    if home_snap is None:
        return None
    home_yes = snapshot_implied_yes(home_snap)
    if home_yes is None:
        return None
    draw_snap = by_outcome.get("draw")
    away_snap = by_outcome.get("away")
    draw_yes = snapshot_implied_yes(draw_snap) if draw_snap else None
    away_yes = snapshot_implied_yes(away_snap) if away_snap else None
    return combine_1x2(home_yes, draw_yes, away_yes)


def build_implied_by_match(
    *,
    match_kickoffs: Mapping[str, datetime],
    mappings: Iterable[MarketMatchMapping],
    snapshots: Iterable[MarketSnapshot],
) -> dict[str, Probabilities]:
    """Map match_id → fee-adjusted 1X2 for every match with a usable quote set."""
    snapshots_by_ticker: dict[str, list[MarketSnapshot]] = defaultdict(list)
    for snapshot in snapshots:
        snapshots_by_ticker[snapshot.market_ticker].append(snapshot)
    mapping_list = list(mappings)
    implied: dict[str, Probabilities] = {}
    for match_id, kickoff in match_kickoffs.items():
        vector = implied_1x2_for_match(
            match_id=match_id,
            kickoff_at=kickoff,
            mappings=mapping_list,
            snapshots_by_ticker=snapshots_by_ticker,
        )
        if vector is not None:
            implied[match_id] = vector
    return implied
