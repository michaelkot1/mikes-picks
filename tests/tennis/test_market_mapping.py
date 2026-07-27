"""Tennis market↔match mapping fixtures: clear, ambiguous, missing alias (T4-3)."""

from __future__ import annotations

from datetime import datetime, timezone

from tennis.markets.discovery import normalize_discovered_market
from tennis.markets.mapping import (
    TennisMatchRow,
    TennisPlayerAlias,
    resolve_market,
)

UTC = timezone.utc

ALIASES = [
    TennisPlayerAlias(player_id="p-moutet", name="Corentin Moutet"),
    TennisPlayerAlias(player_id="p-brooksby", name="Jenson Brooksby"),
    TennisPlayerAlias(player_id="p-giron", name="Marcos Giron"),
    TennisPlayerAlias(player_id="p-herbert", name="Pierre-Hugues Herbert"),
    # Two players sharing a surname → ambiguous when Kalshi says just "Smith"
    TennisPlayerAlias(player_id="p-smith-a", name="John Smith"),
    TennisPlayerAlias(player_id="p-smith-b", name="Jane Smith"),
]

CLEAR_MATCH = TennisMatchRow(
    id="match-moutet-brooksby",
    scheduled_start_at=datetime(2026, 7, 26, 18, 0, tzinfo=UTC),
    player_a_id="p-moutet",
    player_b_id="p-brooksby",
    status="scheduled",
)

AMBIG_MATCH_A = TennisMatchRow(
    id="match-smith-a",
    scheduled_start_at=datetime(2026, 7, 26, 16, 0, tzinfo=UTC),
    player_a_id="p-smith-a",
    player_b_id="p-giron",
    status="scheduled",
)
AMBIG_MATCH_B = TennisMatchRow(
    id="match-smith-b",
    scheduled_start_at=datetime(2026, 7, 26, 20, 0, tzinfo=UTC),
    player_a_id="p-smith-b",
    player_b_id="p-herbert",
    status="scheduled",
)


def _market(
    *,
    ticker: str,
    event_ticker: str,
    yes: str,
    no: str,
    title: str | None = None,
    series: str = "KXATPMATCH",
) -> object:
    return normalize_discovered_market(
        {
            "ticker": ticker,
            "event_ticker": event_ticker,
            "series_ticker": series,
            "title": title or f"Will {yes} win the match?",
            "yes_sub_title": yes,
            "no_sub_title": no,
            "status": "open",
        }
    )


def test_clear_match_maps_with_player_a_outcome() -> None:
    market = _market(
        ticker="KXATPMATCH-26JUL26BROMOU-MOU",
        event_ticker="KXATPMATCH-26JUL26BROMOU",
        yes="Corentin Moutet",
        no="Jenson Brooksby",
    )
    mapping = resolve_market(market, matches=[CLEAR_MATCH], aliases=ALIASES)
    assert mapping.mapping_status == "mapped"
    assert mapping.match_id == "match-moutet-brooksby"
    assert mapping.contract_type == "match_winner"
    assert mapping.contract_outcome == "player_a"


def test_clear_match_maps_player_b_side() -> None:
    market = _market(
        ticker="KXATPMATCH-26JUL26BROMOU-BRO",
        event_ticker="KXATPMATCH-26JUL26BROMOU",
        yes="Jenson Brooksby",
        no="Corentin Moutet",
    )
    mapping = resolve_market(market, matches=[CLEAR_MATCH], aliases=ALIASES)
    assert mapping.mapping_status == "mapped"
    assert mapping.contract_outcome == "player_b"


def test_identical_yes_no_subtitle_maps_one_sided() -> None:
    """Kalshi often duplicates yes_sub_title into no_sub_title on YES contracts."""
    market = _market(
        ticker="KXATPMATCH-26JUL26BROMOU-MOU",
        event_ticker="KXATPMATCH-26JUL26BROMOU",
        yes="Corentin Moutet",
        no="Corentin Moutet",
    )
    mapping = resolve_market(market, matches=[CLEAR_MATCH], aliases=ALIASES)
    assert mapping.mapping_status == "mapped"
    assert mapping.match_id == "match-moutet-brooksby"
    assert mapping.contract_outcome == "player_a"


def test_missing_alias_is_unmapped() -> None:
    market = _market(
        ticker="KXATPMATCH-26JUL26XXXXXX-ZZZ",
        event_ticker="KXATPMATCH-26JUL26XXXXXX",
        yes="Unknown Player",
        no="Also Unknown",
    )
    mapping = resolve_market(market, matches=[CLEAR_MATCH], aliases=ALIASES)
    assert mapping.mapping_status == "unmapped"
    assert mapping.match_id is None
    assert mapping.mapping_note is not None
    assert "no alias" in mapping.mapping_note


def test_ambiguous_yes_subtitle_is_ambiguous() -> None:
    # Surname-only subtitle matches both John and Jane Smith aliases.
    market = _market(
        ticker="KXATPMATCH-26JUL26SMIGIR-SMI",
        event_ticker="KXATPMATCH-26JUL26SMIGIR",
        yes="Smith",
        no="Marcos Giron",
    )
    mapping = resolve_market(
        market,
        matches=[AMBIG_MATCH_A, AMBIG_MATCH_B],
        aliases=ALIASES,
    )
    assert mapping.mapping_status == "ambiguous"
    assert mapping.match_id is None
    assert mapping.mapping_note is not None
    assert "ambiguous" in mapping.mapping_note.lower()


def test_non_primary_prop_stays_unmapped() -> None:
    market = normalize_discovered_market(
        {
            "ticker": "KXATPMATCH-26JUL26BROMOU-SET",
            "event_ticker": "KXATPMATCH-26JUL26BROMOU",
            "series_ticker": "KXATPMATCH",
            "title": "Will Corentin Moutet win the first set?",
            "yes_sub_title": "Corentin Moutet",
            "no_sub_title": "Jenson Brooksby",
            "status": "open",
        }
    )
    assert market.is_primary is False
    mapping = resolve_market(market, matches=[CLEAR_MATCH], aliases=ALIASES)
    assert mapping.mapping_status == "unmapped"
    assert "non-primary" in (mapping.mapping_note or "")
