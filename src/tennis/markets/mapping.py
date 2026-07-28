"""Map Kalshi tennis markets → tennis_matches via aliases + yes_sub_title.

Resolution is deliberately conservative (mirror of MLS markets.mapping):
- Prefer ``yes_sub_title`` / ``no_sub_title`` for player identity.
- Never invent names from ticker crumbs alone.
- Zero evidenced matches → ``unmapped``; more than one → ``ambiguous``.
- Non-primary contracts (props/futures) stay explicitly unmapped.

Ops path defaults: callers should pass **today-only** markets (UTC event
date token). Mapping itself does not invent a today filter — it dates each
market from its event ticker.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Iterable

from tennis.ingestion.name_match import names_match
from tennis.markets.discovery import (
    DiscoveredTennisMarket,
    parse_kalshi_event_date_token,
)
from tennis.markets.models import TennisContractOutcome, TennisMarketMatchMapping


@dataclass(frozen=True)
class TennisMatchRow:
    """Minimal match projection needed for mapping / board display."""

    id: str
    scheduled_start_at: datetime
    player_a_id: str
    player_b_id: str
    status: str
    set_scores: object | None = None
    tournament_name: str | None = None
    surface: str | None = None
    winner_player_id: str | None = None


@dataclass(frozen=True)
class TennisPlayerAlias:
    player_id: str
    name: str
    source_provider: str = ""


def resolve_market(
    market: DiscoveredTennisMarket,
    *,
    matches: Iterable[TennisMatchRow],
    aliases: Iterable[TennisPlayerAlias],
) -> TennisMarketMatchMapping:
    if not market.is_primary:
        return _mapping(
            market,
            "unmapped",
            note="non-primary contract (props/futures OOS for v1)",
        )

    event_date = parse_kalshi_event_date_token(market.event_ticker)
    if event_date is None:
        return _mapping(market, "unmapped", note="no event date in ticker")

    yes_name = (market.yes_sub_title or "").strip()
    no_name = (market.no_sub_title or "").strip()
    if not yes_name:
        return _mapping(
            market,
            "unmapped",
            note="missing yes_sub_title; ticker crumbs alone are insufficient",
        )
    # Kalshi often sets no_sub_title equal to yes_sub_title on per-player
    # YES contracts; treat that as absent opponent evidence (not yes==no).
    if no_name and names_match(yes_name, no_name):
        no_name = ""

    alias_list = list(aliases)
    yes_players = _resolve_player_ids(yes_name, alias_list)
    if not yes_players:
        return _mapping(
            market,
            "unmapped",
            note=f"no alias for yes_sub_title={yes_name!r}",
        )
    if len(yes_players) > 1:
        return _mapping(
            market,
            "ambiguous",
            note=f"ambiguous yes_sub_title={yes_name!r} → {len(yes_players)} players",
        )

    no_players: set[str] = set()
    if no_name:
        no_players = _resolve_player_ids(no_name, alias_list)
        if len(no_players) > 1:
            return _mapping(
                market,
                "ambiguous",
                note=f"ambiguous no_sub_title={no_name!r} → {len(no_players)} players",
            )
        if not no_players:
            return _mapping(
                market,
                "unmapped",
                note=f"no alias for no_sub_title={no_name!r}",
            )

    yes_id = next(iter(yes_players))
    no_id = next(iter(no_players)) if no_players else None

    # Kalshi date token is the US-local event day; late starts may land on
    # the next UTC calendar day, so accept both.
    candidate_days = {event_date, event_date + timedelta(days=1)}
    dated = [
        match
        for match in matches
        if match.scheduled_start_at.astimezone(timezone.utc).date() in candidate_days
    ]
    if not dated:
        return _mapping(market, "unmapped", note=f"no match on {event_date}")

    evidenced = [
        match
        for match in dated
        if _match_evidenced(match, yes_id=yes_id, no_id=no_id)
    ]
    if len(evidenced) == 1:
        match = evidenced[0]
        outcome = _contract_outcome(match, yes_id)
        if outcome is None:
            return _mapping(
                market,
                "unmapped",
                note="yes player not on evidenced match sides",
            )
        return _mapping(
            market,
            "mapped",
            match_id=match.id,
            contract_outcome=outcome,
        )
    if len(evidenced) > 1:
        return _mapping(
            market,
            "ambiguous",
            candidates=tuple(m.id for m in evidenced),
            note="multiple same-day matches share player evidence",
        )
    return _mapping(
        market,
        "unmapped",
        note=f"no player evidence among {len(dated)} match(es) on {event_date}",
    )


def resolve_markets(
    markets: Iterable[DiscoveredTennisMarket],
    *,
    matches: Iterable[TennisMatchRow],
    aliases: Iterable[TennisPlayerAlias],
) -> list[TennisMarketMatchMapping]:
    match_list = list(matches)
    alias_list = list(aliases)
    return [
        resolve_market(market, matches=match_list, aliases=alias_list)
        for market in markets
    ]


def _resolve_player_ids(
    kalshi_name: str,
    aliases: list[TennisPlayerAlias],
) -> set[str]:
    """Unique player_ids whose alias names match the Kalshi subtitle."""
    hits: set[str] = set()
    for alias in aliases:
        if names_match(kalshi_name, alias.name):
            hits.add(alias.player_id)
    return hits


def _match_evidenced(
    match: TennisMatchRow,
    *,
    yes_id: str,
    no_id: str | None,
) -> bool:
    sides = {match.player_a_id, match.player_b_id}
    if yes_id not in sides:
        return False
    if no_id is None:
        return True
    return no_id in sides and no_id != yes_id


def _contract_outcome(
    match: TennisMatchRow,
    yes_id: str,
) -> TennisContractOutcome | None:
    if yes_id == match.player_a_id:
        return "player_a"
    if yes_id == match.player_b_id:
        return "player_b"
    return None


def _mapping(
    market: DiscoveredTennisMarket,
    status: str,
    *,
    match_id: str | None = None,
    candidates: tuple[str, ...] = (),
    note: str | None = None,
    contract_outcome: TennisContractOutcome | None = None,
) -> TennisMarketMatchMapping:
    return TennisMarketMatchMapping(
        market_ticker=market.market_ticker,
        series_ticker=market.series_ticker or None,
        mapping_status=status,  # type: ignore[arg-type]
        match_id=match_id,
        contract_type=market.contract_type,
        contract_outcome=contract_outcome,
        candidate_match_ids=candidates,
        mapping_note=note,
        is_primary=market.is_primary,
    )


def filter_matches_for_event_date(
    matches: Iterable[TennisMatchRow],
    event_date: date,
) -> list[TennisMatchRow]:
    """Helper for tests / callers: matches on event_date or event_date+1 UTC."""
    days = {event_date, event_date + timedelta(days=1)}
    return [
        m
        for m in matches
        if m.scheduled_start_at.astimezone(timezone.utc).date() in days
    ]
