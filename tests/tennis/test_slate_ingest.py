"""Slate ingest and name-filter tests (no live API in CI)."""

from __future__ import annotations

from datetime import date, datetime, timezone

from tennis.ingestion.models import NormalizedPlayer, NormalizedTennisMatch
from tennis.ingestion.name_match import (
    filter_matches_for_slate,
    names_match,
    normalize_player_name,
)
from tennis.ingestion.repository import TennisMatchRepository
from tennis.ingestion.slate import run_slate_from_settings, run_slate_ingest
from tennis.markets.discovery import extract_slate_from_markets
from fake_supabase import FakeTennisSupabaseClient


def _match(
    *,
    external_id: str,
    player_a: str,
    player_b: str,
    player_a_ext: str | None = None,
    player_b_ext: str | None = None,
) -> NormalizedTennisMatch:
    return NormalizedTennisMatch(
        source_provider="livetennis",
        external_id=external_id,
        season=2026,
        scheduled_start_at=datetime(2026, 7, 26, 12, 0, tzinfo=timezone.utc),
        player_a=NormalizedPlayer(
            source_provider="livetennis",
            external_player_id=player_a_ext or f"a-{external_id}",
            name=player_a,
            tour="ATP",
        ),
        player_b=NormalizedPlayer(
            source_provider="livetennis",
            external_player_id=player_b_ext or f"b-{external_id}",
            name=player_b,
            tour="ATP",
        ),
        status="completed",
        tour="ATP",
        winner_side="A",
    )


class SlateFixtureProvider:
    name = "livetennis"

    def __init__(self, *, live: list, scheduled: list, history: list) -> None:
        self._live = live
        self._scheduled = scheduled
        self._history = history
        self.history_calls: list[tuple[date, date]] = []

    def fetch_status_matches(self, *, status: str) -> list[NormalizedTennisMatch]:
        if status == "live":
            return list(self._live)
        if status in {"scheduled", "upcoming"}:
            return list(self._scheduled) if status == "scheduled" else []
        return []

    def fetch_matches(self, *, date_start: date, date_stop: date) -> list[NormalizedTennisMatch]:
        self.history_calls.append((date_start, date_stop))
        return list(self._history)

    def fetch_rankings(self, *, tour: str) -> list:
        return []


def test_normalize_and_names_match() -> None:
    assert normalize_player_name("  Marcos Giron ") == "marcos giron"
    assert names_match("Giron", "Marcos Giron")
    assert names_match("Corentin Moutet", "Corentin Moutet")
    assert not names_match("Brooksby", "Grigor Dimitrov")


def test_filter_matches_for_slate() -> None:
    matches = [
        _match(external_id="1", player_a="Jenson Brooksby", player_b="Corentin Moutet"),
        _match(external_id="2", player_a="Grigor Dimitrov", player_b="Moise Kouame"),
        _match(external_id="3", player_a="Unrelated A", player_b="Unrelated B"),
    ]
    kept = filter_matches_for_slate(
        matches,
        {"Corentin Moutet", "Grigor Dimitrov"},
    )
    assert {m.external_id for m in kept} == {"1", "2"}


def test_extract_slate_from_markets() -> None:
    markets = [
        {
            "event_ticker": "KXATPMATCH-26JUL26BROMOU",
            "yes_sub_title": "Corentin Moutet",
            "no_sub_title": "Jenson Brooksby",
        },
        {
            "event_ticker": "KXATPMATCH-26JUL26BROMOU",
            "yes_sub_title": "Jenson Brooksby",
            "no_sub_title": "Corentin Moutet",
        },
    ]
    names, events = extract_slate_from_markets(
        markets, today=date(2026, 7, 26), today_only=True
    )
    assert events == ["KXATPMATCH-26JUL26BROMOU"]
    assert set(names) == {"Corentin Moutet", "Jenson Brooksby"}


def test_run_slate_ingest_filters_and_upserts() -> None:
    provider = SlateFixtureProvider(
        live=[
            _match(
                external_id="live",
                player_a="Marcos Giron",
                player_b="Other",
                player_a_ext="giron-1",
            )
        ],
        scheduled=[],
        history=[
            _match(
                external_id="hist1",
                player_a="Marcos Giron",
                player_b="Past Opponent",
                player_a_ext="giron-1",
            ),
            _match(external_id="hist2", player_a="Noise A", player_b="Noise B"),
        ],
    )
    client = FakeTennisSupabaseClient()
    summary = run_slate_ingest(
        player_names=["Giron"],
        kalshi_events=["KXATPMATCH-TEST"],
        provider=provider,
        repository=TennisMatchRepository(client),
        date_start=date(2026, 6, 1),
        date_stop=date(2026, 7, 26),
        dry_run=False,
    )
    assert summary.kalshi_events == ["KXATPMATCH-TEST"]
    assert summary.player_names == ["Giron"]
    assert summary.fixtures_fetched == 3
    assert summary.fixtures_kept == 2
    assert summary.matches_upserted == 2
    assert len(client.tables["tennis_matches"]) == 2


def test_run_slate_from_settings_uses_injected_kalshi_markets() -> None:
    markets = [
        {
            "event_ticker": "KXWTAMATCH-26JUL26SABOPP",
            "yes_sub_title": "Aryna Sabalenka",
            "no_sub_title": "Opponent",
        },
    ]
    provider = SlateFixtureProvider(
        live=[],
        scheduled=[],
        history=[
            _match(external_id="wta1", player_a="Aryna Sabalenka", player_b="Opponent"),
        ],
    )
    summary = run_slate_from_settings(
        dry_run=True,
        allow_live=True,
        provider=provider,
        kalshi_markets=markets,
        today=date(2026, 7, 26),
    )
    assert summary.player_names == ["Aryna Sabalenka", "Opponent"]
    assert summary.fixtures_kept == 1
    assert summary.dry_run is True
