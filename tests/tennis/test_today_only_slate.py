"""Today-only Kalshi slate filter tests (UTC date token in event ticker)."""

from __future__ import annotations

from datetime import date, datetime, timedelta, timezone

from tennis.ingestion.models import NormalizedPlayer, NormalizedTennisMatch
from tennis.ingestion.slate import (
    DEFAULT_SLATE_HISTORY_DAYS,
    LIVETENNIS_HISTORY_EARLIEST,
    default_slate_history_window,
    filter_scheduled_matches_for_utc_today,
    run_slate_from_settings,
)
from tennis.markets.discovery import (
    extract_slate_from_markets,
    filter_markets_for_utc_today,
    parse_kalshi_event_date_token,
)


def test_parse_kalshi_event_date_token() -> None:
    # Kalshi tennis tokens are YY + MON + DD (year-first).
    assert parse_kalshi_event_date_token("KXATPMATCH-26JUL26BROMOU") == date(
        2026, 7, 26
    )
    assert parse_kalshi_event_date_token("KXWTAMATCH-26JUL27SAMNOS") == date(
        2026, 7, 27
    )
    assert parse_kalshi_event_date_token("KXATPMATCH-26JUL28GIRHEW") == date(
        2026, 7, 28
    )
    assert parse_kalshi_event_date_token("KXATPMATCH-TEST") is None


def test_today_only_slate_excludes_tomorrow_event_players() -> None:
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
        {
            "event_ticker": "KXATPMATCH-26JUL27GIRHEW",
            "yes_sub_title": "Marcos Giron",
            "no_sub_title": "Pierre-Hugues Herbert",
        },
        {
            "event_ticker": "KXATPMATCH-26JUL27GIRHEW",
            "yes_sub_title": "Pierre-Hugues Herbert",
            "no_sub_title": "Marcos Giron",
        },
    ]
    today = date(2026, 7, 26)
    names, events = extract_slate_from_markets(markets, today=today, today_only=True)

    assert events == ["KXATPMATCH-26JUL26BROMOU"]
    assert set(names) == {"Corentin Moutet", "Jenson Brooksby"}
    assert "Marcos Giron" not in names
    assert "Pierre-Hugues Herbert" not in names

    kept = filter_markets_for_utc_today(markets, today=today)
    kept_players: set[str] = set()
    for market in kept:
        for field in ("yes_sub_title", "no_sub_title"):
            kept_players.add(str(market[field]))
    assert kept_players == {"Corentin Moutet", "Jenson Brooksby"}
    assert kept_players.issubset(
        {
            str(m.get("yes_sub_title") or "")
            for m in markets
            if parse_kalshi_event_date_token(str(m.get("event_ticker") or "")) == today
        }
        | {
            str(m.get("no_sub_title") or "")
            for m in markets
            if parse_kalshi_event_date_token(str(m.get("event_ticker") or "")) == today
        }
    )


def test_run_slate_from_settings_today_only_player_set() -> None:
    today = date(2026, 7, 26)
    markets = [
        {
            "event_ticker": "KXATPMATCH-26JUL26BROMOU",
            "yes_sub_title": "Corentin Moutet",
            "no_sub_title": "Jenson Brooksby",
        },
        {
            "event_ticker": "KXATPMATCH-26JUL27KOUDIM",
            "yes_sub_title": "Grigor Dimitrov",
            "no_sub_title": "Moise Kouame",
        },
    ]

    class EmptyProvider:
        name = "livetennis"

        def fetch_status_matches(self, *, status: str):
            return []

        def fetch_matches(self, *, date_start, date_stop):
            return []

        def fetch_rankings(self, *, tour: str):
            return []

    summary = run_slate_from_settings(
        dry_run=True,
        allow_live=True,
        provider=EmptyProvider(),
        kalshi_markets=markets,
        today=today,
    )
    assert set(summary.player_names) == {"Corentin Moutet", "Jenson Brooksby"}
    assert summary.kalshi_events == ["KXATPMATCH-26JUL26BROMOU"]
    assert "Grigor Dimitrov" not in summary.player_names


def test_default_slate_history_window_is_narrow_not_full_season() -> None:
    today = date(2026, 7, 26)
    start, stop = default_slate_history_window(today=today)
    assert stop == today
    assert start == max(
        LIVETENNIS_HISTORY_EARLIEST, today - timedelta(days=DEFAULT_SLATE_HISTORY_DAYS)
    )
    assert (stop - start).days <= DEFAULT_SLATE_HISTORY_DAYS
    # Must not stretch back to Jan 1 of the season.
    assert start > date(2026, 1, 1)


def test_extract_slate_today_only_false_allows_multi_day() -> None:
    markets = [
        {
            "event_ticker": "KXATPMATCH-26JUL26BROMOU",
            "yes_sub_title": "A",
            "no_sub_title": "B",
        },
        {
            "event_ticker": "KXATPMATCH-26JUL27GIRHEW",
            "yes_sub_title": "C",
            "no_sub_title": "D",
        },
    ]
    names, events = extract_slate_from_markets(
        markets, today=date(2026, 7, 26), today_only=False
    )
    assert set(events) == {
        "KXATPMATCH-26JUL26BROMOU",
        "KXATPMATCH-26JUL27GIRHEW",
    }
    assert set(names) == {"A", "B", "C", "D"}


def test_filter_scheduled_matches_for_utc_today() -> None:
    today = date(2026, 7, 26)

    def _m(ext: str, day: int) -> NormalizedTennisMatch:
        return NormalizedTennisMatch(
            source_provider="livetennis",
            external_id=ext,
            season=2026,
            scheduled_start_at=datetime(2026, 7, day, 15, 0, tzinfo=timezone.utc),
            player_a=NormalizedPlayer(
                source_provider="livetennis",
                external_player_id=f"a-{ext}",
                name="A",
            ),
            player_b=NormalizedPlayer(
                source_provider="livetennis",
                external_player_id=f"b-{ext}",
                name="B",
            ),
            status="scheduled",
        )

    kept = filter_scheduled_matches_for_utc_today(
        [_m("today", 26), _m("tomorrow", 27)],
        today=today,
    )
    assert [m.external_id for m in kept] == ["today"]
