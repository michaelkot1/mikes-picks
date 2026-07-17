"""Market-match mapping tests: mapped, ambiguous, unmapped — never guessed."""

from __future__ import annotations

from datetime import date, datetime, timezone

from fake_supabase import FakeSupabaseClient

from markets.discovery import DiscoveredMarket
from markets.mapping import (
    MatchRow,
    TeamAlias,
    parse_ticker_event,
    resolve_market,
    resolve_markets,
)
from markets.repository import MarketRepository

UTC = timezone.utc

ALIASES = [
    TeamAlias(team_id="t-sea", name="Seattle Sounders FC"),
    TeamAlias(team_id="t-por", name="Portland Timbers"),
    TeamAlias(team_id="t-nyc", name="New York City FC"),
    TeamAlias(team_id="t-nyr", name="New York Red Bulls"),
    TeamAlias(team_id="t-tor", name="Toronto FC"),
]

SEA_POR = MatchRow(
    id="match-seapor",
    kickoff_at=datetime(2025, 7, 19, 19, 30, tzinfo=UTC),
    home_team_id="t-sea",
    away_team_id="t-por",
    status="notstarted",
)
NYC_TOR = MatchRow(
    id="match-nyctor",
    kickoff_at=datetime(2025, 8, 2, 23, 30, tzinfo=UTC),
    home_team_id="t-nyc",
    away_team_id="t-tor",
    status="notstarted",
)
NYR_TOR = MatchRow(
    id="match-nyrtor",
    kickoff_at=datetime(2025, 8, 2, 20, 0, tzinfo=UTC),
    home_team_id="t-nyr",
    away_team_id="t-tor",
    status="notstarted",
)


def _market(
    ticker: str,
    title: str,
    *,
    event_title: str | None = None,
    contract_type: str = "team_win",
) -> DiscoveredMarket:
    return DiscoveredMarket(
        market_ticker=ticker,
        series_ticker="KXMLSGAME",
        event_ticker=ticker.rsplit("-", 1)[0],
        title=title,
        yes_sub_title="",
        status="open",
        contract_type=contract_type,
        event_title=event_title,
    )


def test_parse_ticker_event() -> None:
    assert parse_ticker_event("KXMLSGAME-25JUL19SEAPOR-SEA") == (
        date(2025, 7, 19),
        "SEAPOR",
    )
    assert parse_ticker_event("NODATEHERE") == (None, "")


def test_unique_same_day_match_with_team_evidence_maps() -> None:
    market = _market(
        "KXMLSGAME-25JUL19SEAPOR-SEA",
        "Seattle vs Portland Winner?",
        event_title="Seattle Sounders FC vs Portland Timbers",
    )
    mapping = resolve_market(market, matches=[SEA_POR, NYC_TOR], aliases=ALIASES)

    assert mapping.mapping_status == "mapped"
    assert mapping.match_id == "match-seapor"
    assert mapping.contract_type == "team_win"
    assert mapping.contract_outcome == "home"


def test_away_suffix_maps_to_away_outcome() -> None:
    market = _market(
        "KXMLSGAME-25JUL19SEAPOR-POR",
        "Seattle vs Portland Winner?",
        event_title="Seattle Sounders FC vs Portland Timbers",
    )
    mapping = resolve_market(market, matches=[SEA_POR], aliases=ALIASES)
    assert mapping.mapping_status == "mapped"
    assert mapping.contract_outcome == "away"


def test_draw_market_maps_to_draw_outcome() -> None:
    market = _market(
        "KXMLSGAME-25JUL19SEAPOR-TIE",
        "Seattle vs Portland Winner?",
        event_title="Seattle Sounders FC vs Portland Timbers",
        contract_type="draw",
    )
    mapping = resolve_market(market, matches=[SEA_POR], aliases=ALIASES)
    assert mapping.mapping_status == "mapped"
    assert mapping.contract_outcome == "draw"


def test_non_1x2_mapped_match_has_null_outcome() -> None:
    market = _market(
        "KXMLSTOTAL-25JUL19SEAPOR-2",
        "Seattle vs Portland total goals over 2.5?",
        event_title="Seattle Sounders FC vs Portland Timbers",
        contract_type="total",
    )
    # Totals still need team evidence to map to a match; outcome stays null.
    mapping = resolve_market(market, matches=[SEA_POR], aliases=ALIASES)
    assert mapping.mapping_status == "mapped"
    assert mapping.contract_outcome is None


def test_kickoff_on_next_utc_day_still_maps() -> None:
    # ET evening kickoff stored as next-day UTC; ticker carries the local date.
    late_match = MatchRow(
        id="match-late",
        kickoff_at=datetime(2025, 7, 20, 2, 0, tzinfo=UTC),
        home_team_id="t-sea",
        away_team_id="t-por",
        status="notstarted",
    )
    market = _market(
        "KXMLSGAME-25JUL19SEAPOR-POR",
        "Seattle vs Portland Winner?",
    )
    mapping = resolve_market(market, matches=[late_match], aliases=ALIASES)
    assert mapping.mapping_status == "mapped"
    assert mapping.match_id == "match-late"


def test_two_same_day_matches_with_shared_evidence_are_ambiguous() -> None:
    # "New York" evidences both NYCFC and Red Bulls; Toronto plays in both.
    market = _market(
        "KXMLSGAME-25AUG02NYTOR-NY",
        "New York vs Toronto Winner?",
    )
    mapping = resolve_market(market, matches=[NYC_TOR, NYR_TOR], aliases=ALIASES)

    assert mapping.mapping_status == "ambiguous"
    assert mapping.match_id is None
    assert set(mapping.candidate_match_ids) == {"match-nyctor", "match-nyrtor"}


def test_no_match_on_event_date_is_unmapped() -> None:
    market = _market(
        "KXMLSGAME-25DEC25SEAPOR-SEA",
        "Seattle vs Portland Winner?",
    )
    mapping = resolve_market(market, matches=[SEA_POR], aliases=ALIASES)
    assert mapping.mapping_status == "unmapped"
    assert "no match on" in (mapping.mapping_note or "")


def test_no_team_evidence_is_unmapped_not_guessed() -> None:
    # A same-day match exists, but nothing ties this market to those teams.
    market = _market(
        "KXMLSGAME-25JUL19XXXYYY-XXX",
        "Mystery Club vs Unknown United Winner?",
    )
    mapping = resolve_market(market, matches=[SEA_POR], aliases=ALIASES)
    assert mapping.mapping_status == "unmapped"
    assert "no team evidence" in (mapping.mapping_note or "")


def test_ticker_without_date_is_unmapped() -> None:
    market = _market("KXMLSCUP-CHAMPION-SEA", "MLS Cup Champion?")
    mapping = resolve_market(market, matches=[SEA_POR], aliases=ALIASES)
    assert mapping.mapping_status == "unmapped"
    assert mapping.mapping_note == "no event date in ticker"


def test_resolve_markets_batch_and_repository_reads() -> None:
    client = FakeSupabaseClient()
    client.tables["matches"].append(
        {
            "id": "match-seapor",
            "kickoff_at": "2025-07-19T19:30:00Z",
            "home_team_id": "t-sea",
            "away_team_id": "t-por",
            "status": "notstarted",
        }
    )
    client.tables["team_aliases"].extend(
        {"team_id": alias.team_id, "name": alias.name} for alias in ALIASES
    )
    repository = MarketRepository(client)

    matches = repository.load_matches()
    aliases = repository.load_team_aliases()
    assert len(matches) == 1
    assert matches[0].kickoff_at == datetime(2025, 7, 19, 19, 30, tzinfo=UTC)
    assert len(aliases) == len(ALIASES)

    market = _market(
        "KXMLSGAME-25JUL19SEAPOR-SEA",
        "Seattle vs Portland Winner?",
    )
    mappings = resolve_markets([market], matches=matches, aliases=aliases)
    assert [m.mapping_status for m in mappings] == ["mapped"]

    repository.upsert_mappings(mappings)
    stored = repository.load_mappings()
    assert len(stored) == 1
    assert stored[0]["match_id"] == "match-seapor"
    # Re-running mapping stays idempotent (single row per ticker).
    repository.upsert_mappings(mappings)
    assert len(repository.load_mappings()) == 1
