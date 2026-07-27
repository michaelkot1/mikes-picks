"""Market↔match mapping: ticker/title parsing resolved against team aliases.

Resolution is deliberately conservative — a market maps to a match only when
the event date parsed from the ticker narrows candidates AND both the home
and away team of a candidate are evidenced by the market/event text or the
ticker team codes. Zero evidenced candidates → ``unmapped``; more than one →
``ambiguous`` with the candidate ids recorded. We never guess.

Mapped 1X2 markets also carry an explicit ``contract_outcome`` (home/draw/
away). Team-win markets that cannot be attributed to exactly one side stay
mapped to the match but leave ``contract_outcome`` null so edge math rejects
them rather than guessing.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Iterable

from markets.discovery import DiscoveredMarket
from markets.models import ContractOutcome, MarketMatchMapping
from markets.props import annotate_prop_mapping

_ONE_X_TWO_TYPES = frozenset({"team_win", "draw"})

_MONTHS = {
    "JAN": 1, "FEB": 2, "MAR": 3, "APR": 4, "MAY": 5, "JUN": 6,
    "JUL": 7, "AUG": 8, "SEP": 9, "OCT": 10, "NOV": 11, "DEC": 12,
}
# Event segment like "25JUL19SEAPOR": 2-digit year, month, day, team codes.
_TICKER_DATE = re.compile(r"-(\d{2})(JAN|FEB|MAR|APR|MAY|JUN|JUL|AUG|SEP|OCT|NOV|DEC)(\d{2})([A-Z0-9]*)")
# Generic tokens that never identify a specific MLS club on their own.
_GENERIC_WORDS = frozenset(
    {"FC", "SC", "CF", "CLUB", "THE", "OF", "UNITED", "CITY", "REAL"}
)


@dataclass(frozen=True)
class MatchRow:
    """Minimal match projection needed for mapping."""

    id: str
    kickoff_at: datetime
    home_team_id: str
    away_team_id: str
    status: str


@dataclass(frozen=True)
class TeamAlias:
    team_id: str
    name: str


def parse_ticker_event(ticker: str) -> tuple[date | None, str]:
    """Extract (event date, team-code blob) from a Kalshi market ticker."""
    found = _TICKER_DATE.search(ticker.upper())
    if not found:
        return None, ""
    year_2, month_name, day, codes = found.groups()
    try:
        parsed = date(2000 + int(year_2), _MONTHS[month_name], int(day))
    except ValueError:
        return None, ""
    return parsed, codes


def resolve_market(
    market: DiscoveredMarket,
    *,
    matches: Iterable[MatchRow],
    aliases: Iterable[TeamAlias],
) -> MarketMatchMapping:
    event_date, code_blob = parse_ticker_event(market.market_ticker)
    if event_date is None:
        return _mapping(market, "unmapped", note="no event date in ticker")

    # Kalshi encodes the US-local event date; late-evening kickoffs land on
    # the next UTC day, so accept both.
    candidate_days = {event_date, event_date + timedelta(days=1)}
    dated = [
        match
        for match in matches
        if match.kickoff_at.astimezone(timezone.utc).date() in candidate_days
    ]
    if not dated:
        return _mapping(market, "unmapped", note=f"no match on {event_date}")

    alias_list = list(aliases)
    text = _normalize_text(
        " ".join(
            part
            for part in (market.title, market.yes_sub_title, market.event_title)
            if part
        )
    )
    evidenced = [
        match
        for match in dated
        if _team_evidenced(match.home_team_id, alias_list, text, code_blob)
        and _team_evidenced(match.away_team_id, alias_list, text, code_blob)
    ]

    if len(evidenced) == 1:
        match = evidenced[0]
        outcome = resolve_contract_outcome(market, match=match, aliases=alias_list)
        note = None
        if market.contract_type in _ONE_X_TWO_TYPES and outcome is None:
            note = "mapped match but ambiguous home/away contract side"
        mapping = _mapping(
            market,
            "mapped",
            match_id=match.id,
            contract_outcome=outcome,
            note=note,
        )
        return annotate_prop_mapping(mapping, market)
    if len(evidenced) > 1:
        return _mapping(
            market,
            "ambiguous",
            candidates=tuple(match.id for match in evidenced),
            note="multiple same-day matches share team evidence",
        )
    return _mapping(
        market,
        "unmapped",
        note=f"no team evidence among {len(dated)} match(es) on {event_date}",
    )


def resolve_contract_outcome(
    market: DiscoveredMarket,
    *,
    match: MatchRow,
    aliases: Iterable[TeamAlias],
) -> ContractOutcome | None:
    """Map a discovered market onto home/draw/away for a known match.

    Non-1X2 contract types (total/spread/btts/unknown) return None.
    Draw markets return ``draw``. Team-win markets must uniquely evidence
    the home or away side via ticker suffix and/or YES subtitle/title text.
    """
    if market.contract_type == "draw":
        return "draw"
    if market.contract_type != "team_win":
        return None

    alias_list = list(aliases)
    suffix = (
        market.market_ticker.rsplit("-", 1)[-1].upper()
        if "-" in market.market_ticker
        else ""
    )
    if suffix in {"TIE", "DRAW", "T"}:
        return "draw"

    yes_text = _normalize_text(market.yes_sub_title or "")
    home_hit = _side_evidenced(match.home_team_id, alias_list, yes_text, suffix)
    away_hit = _side_evidenced(match.away_team_id, alias_list, yes_text, suffix)
    if home_hit and not away_hit:
        return "home"
    if away_hit and not home_hit:
        return "away"
    return None


def _side_evidenced(
    team_id: str,
    aliases: list[TeamAlias],
    yes_text: str,
    suffix: str,
) -> bool:
    """YES-side attribution from subtitle text and/or ticker suffix codes.

    Deliberately ignores the shared event/market title (which names both
    clubs) so home and away cannot both light up from the same string.
    """
    for alias in aliases:
        if alias.team_id != team_id:
            continue
        normalized = _normalize_text(alias.name)
        if yes_text:
            if normalized and normalized in yes_text:
                return True
            words = [w for w in normalized.split() if w not in _GENERIC_WORDS]
            for word in words:
                if len(word) >= 4 and re.search(rf"\b{re.escape(word)}\b", yes_text):
                    return True
        if suffix:
            words = [w for w in normalized.split() if w not in _GENERIC_WORDS]
            for code in _candidate_codes(words):
                if code == suffix:
                    return True
    return False


def resolve_markets(
    markets: Iterable[DiscoveredMarket],
    *,
    matches: Iterable[MatchRow],
    aliases: Iterable[TeamAlias],
) -> list[MarketMatchMapping]:
    match_list = list(matches)
    alias_list = list(aliases)
    return [
        resolve_market(market, matches=match_list, aliases=alias_list)
        for market in markets
    ]


def _team_evidenced(
    team_id: str,
    aliases: list[TeamAlias],
    text: str,
    code_blob: str,
) -> bool:
    """A team counts as evidenced if its alias text appears in the market
    text, a distinctive alias word appears as a whole word, or a plausible
    3-letter code derived from its alias words appears in the ticker codes."""
    for alias in aliases:
        if alias.team_id != team_id:
            continue
        normalized = _normalize_text(alias.name)
        if normalized and normalized in text:
            return True
        words = [w for w in normalized.split() if w not in _GENERIC_WORDS]
        for word in words:
            if len(word) >= 4 and re.search(rf"\b{re.escape(word)}\b", text):
                return True
        if code_blob:
            for code in _candidate_codes(words):
                if code in code_blob:
                    return True
    return False


def _candidate_codes(words: list[str]) -> set[str]:
    codes = {word[:3] for word in words if len(word) >= 3}
    if len(words) >= 2:
        codes.add("".join(word[0] for word in words)[:3])
    return codes


def _normalize_text(value: str) -> str:
    return re.sub(r"[^A-Z0-9 ]+", " ", value.upper()).strip()


def _mapping(
    market: DiscoveredMarket,
    status: str,
    *,
    match_id: str | None = None,
    candidates: tuple[str, ...] = (),
    note: str | None = None,
    contract_outcome: ContractOutcome | None = None,
) -> MarketMatchMapping:
    return MarketMatchMapping(
        market_ticker=market.market_ticker,
        series_ticker=market.series_ticker or None,
        mapping_status=status,  # type: ignore[arg-type]
        match_id=match_id,
        contract_type=market.contract_type,
        contract_outcome=contract_outcome,
        candidate_match_ids=candidates,
        mapping_note=note,
    )
