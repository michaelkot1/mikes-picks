"""Deprecated API-Tennis provider (optional legacy).

Primary provider is LiveTennisAPI — see ``providers.livetennis``.
Kept for fixture/normalize reference only; not used by the default pipeline.
"""

from __future__ import annotations

import logging
import re
from datetime import date, datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo

import httpx

from tennis.ingestion.models import (
    NormalizedPlayer,
    NormalizedRanking,
    NormalizedTennisMatch,
)

API_TENNIS_BASE = "https://api.api-tennis.com/tennis/"
PROVIDER_NAME = "api_tennis"
DEFAULT_API_TZ = ZoneInfo("Europe/Berlin")

# Kalshi-relevant singles (T1-6): KXATPMATCH / KXWTAMATCH today, including
# tour main draw + qualification. Also ingest Challenger singles so lower-tier
# events that still appear under those Kalshi series are not filtered out.
# Docs: 265 Atp Singles, 266 Wta Singles, 281 Challenger Men Singles;
# Challenger Women Singles key taken from get_events when available (name match).
ATP_SINGLES_EVENT_TYPE_KEY = "265"
WTA_SINGLES_EVENT_TYPE_KEY = "266"
CHALLENGER_MEN_SINGLES_EVENT_TYPE_KEY = "281"
KALSHI_RELEVANT_EVENT_TYPE_KEYS = {
    ATP_SINGLES_EVENT_TYPE_KEY: "ATP",
    WTA_SINGLES_EVENT_TYPE_KEY: "WTA",
    CHALLENGER_MEN_SINGLES_EVENT_TYPE_KEY: "ATP",
}
KALSHI_RELEVANT_EVENT_TYPE_NAMES = {
    "atp singles": "ATP",
    "wta singles": "WTA",
    "challenger men singles": "ATP",
    "challenger women singles": "WTA",
}
# Backward-compatible aliases used by older call sites / tests.
TOUR_EVENT_TYPE_KEYS = KALSHI_RELEVANT_EVENT_TYPE_KEYS
TOUR_EVENT_TYPE_NAMES = KALSHI_RELEVANT_EVENT_TYPE_NAMES


class ApiTennisProvider:
    """Live HTTP client for API-Tennis (not used in CI)."""

    name = PROVIDER_NAME

    def __init__(
        self,
        api_key: str,
        *,
        client: httpx.Client | None = None,
        timeout_seconds: float = 60.0,
    ) -> None:
        if not api_key.strip():
            raise ValueError("api_key must be non-empty")
        self._api_key = api_key
        self._client = client
        self._timeout = timeout_seconds

    def fetch_matches(
        self,
        *,
        date_start: date,
        date_stop: date,
    ) -> list[NormalizedTennisMatch]:
        if date_stop < date_start:
            raise ValueError("date_stop must be >= date_start")
        matches: list[NormalizedTennisMatch] = []
        for event_type_key in KALSHI_RELEVANT_EVENT_TYPE_KEYS:
            payload = self._get(
                {
                    "method": "get_fixtures",
                    "date_start": date_start.isoformat(),
                    "date_stop": date_stop.isoformat(),
                    "event_type_key": event_type_key,
                    "timezone": "UTC",
                }
            )
            result = payload.get("result")
            if not isinstance(result, list):
                continue
            for raw in result:
                if not isinstance(raw, dict):
                    continue
                # Skip API error envelopes (cod/msg) that appear as result rows.
                if "event_key" not in raw and ("cod" in raw or "msg" in raw):
                    continue
                normalized = normalize_api_tennis_fixture(raw)
                if normalized is not None:
                    matches.append(normalized)
        return matches

    def fetch_rankings(self, *, tour: str) -> list[NormalizedRanking]:
        cleaned = tour.strip().upper()
        if cleaned not in {"ATP", "WTA"}:
            raise ValueError("tour must be ATP or WTA")
        payload = self._get({"method": "get_standings", "event_type": cleaned})
        result = payload.get("result")
        if not isinstance(result, list):
            return []
        as_of = datetime.now(timezone.utc).date()
        rankings: list[NormalizedRanking] = []
        for raw in result:
            if not isinstance(raw, dict):
                continue
            normalized = normalize_api_tennis_standing(raw, as_of_date=as_of)
            if normalized is not None:
                rankings.append(normalized)
        return rankings

    def _get(self, params: dict[str, str]) -> dict[str, Any]:
        # Pass APIkey via httpx params but never log the full URL (key is a query param).
        query = {"APIkey": self._api_key, **params}
        # Disable httpx URL logging for this call path — APIkey must not appear in logs.
        httpx_logger = logging.getLogger("httpx")
        prior_level = httpx_logger.level
        httpx_logger.setLevel(logging.WARNING)
        try:
            if self._client is not None:
                response = self._client.get(API_TENNIS_BASE, params=query)
                response.raise_for_status()
                payload = response.json()
            else:
                with httpx.Client(timeout=self._timeout) as client:
                    response = client.get(API_TENNIS_BASE, params=query)
                    response.raise_for_status()
                    payload = response.json()
        finally:
            httpx_logger.setLevel(prior_level)
        if not isinstance(payload, dict):
            raise RuntimeError("unexpected API-Tennis payload shape")
        _raise_if_api_tennis_error(payload)
        return payload


def _raise_if_api_tennis_error(payload: dict[str, Any]) -> None:
    """API-Tennis returns HTTP 200 with error envelopes for bad credentials."""
    if str(payload.get("error") or "") in {"1", "true", "True"}:
        result = payload.get("result")
        detail = ""
        if isinstance(result, list) and result and isinstance(result[0], dict):
            detail = str(result[0].get("msg") or result[0].get("cod") or "")
        raise RuntimeError(
            f"API-Tennis error response{f': {detail}' if detail else ''}"
        )
    # Some responses use success=0 / missing success with cod rows.
    result = payload.get("result")
    if isinstance(result, list) and result and isinstance(result[0], dict):
        first = result[0]
        if "event_key" not in first and "player_key" not in first:
            if first.get("cod") is not None or (
                isinstance(first.get("msg"), str) and "credential" in first["msg"].lower()
            ):
                raise RuntimeError(
                    f"API-Tennis error response: {first.get('msg') or first.get('cod')}"
                )


def normalize_api_tennis_fixture(raw: dict[str, Any]) -> NormalizedTennisMatch | None:
    """Normalize one get_fixtures row; skip non-Kalshi-relevant / incomplete rows."""
    tour = _infer_tour(raw)
    if tour is None:
        return None

    external_id = _as_str(raw.get("event_key"))
    player_a_id = _as_str(raw.get("first_player_key"))
    player_b_id = _as_str(raw.get("second_player_key"))
    player_a_name = _as_str(raw.get("event_first_player"))
    player_b_name = _as_str(raw.get("event_second_player"))
    if not all([external_id, player_a_id, player_b_id, player_a_name, player_b_name]):
        return None
    if player_a_id == player_b_id:
        return None

    scheduled = _parse_event_start(
        _as_str(raw.get("event_date")),
        _as_str(raw.get("event_time")),
        timezone_name=_as_str(raw.get("timezone")) or "UTC",
    )
    if scheduled is None:
        return None

    season = _parse_season(raw.get("tournament_season"), scheduled)
    status_raw = _as_str(raw.get("event_status")) or "unknown"
    status = status_raw.strip().lower() or "unknown"
    is_retirement = bool(re.search(r"retir", status, flags=re.IGNORECASE))
    is_walkover = bool(re.search(r"walk.?over|\bw/?o\b", status, flags=re.IGNORECASE))

    set_scores = _normalize_set_scores(raw.get("scores"))
    winner_side = _winner_side(raw.get("event_winner"))

    return NormalizedTennisMatch(
        source_provider=PROVIDER_NAME,
        external_id=external_id,
        season=season,
        scheduled_start_at=scheduled,
        player_a=NormalizedPlayer(
            source_provider=PROVIDER_NAME,
            external_player_id=player_a_id,
            name=player_a_name,
            tour=tour,
        ),
        player_b=NormalizedPlayer(
            source_provider=PROVIDER_NAME,
            external_player_id=player_b_id,
            name=player_b_name,
            tour=tour,
        ),
        tournament_name=_as_str(raw.get("tournament_name")),
        tournament_key=_as_str(raw.get("tournament_key")),
        tour=tour,
        event_type=_as_str(raw.get("event_type_type")),
        surface=_as_str(raw.get("event_surface")) or _as_str(raw.get("surface")),
        best_of=None,
        status=status,
        set_scores=set_scores,
        winner_side=winner_side,
        is_retirement=is_retirement,
        is_walkover=is_walkover,
    )


def normalize_api_tennis_standing(
    raw: dict[str, Any],
    *,
    as_of_date: date,
) -> NormalizedRanking | None:
    """Normalize one get_standings row."""
    tour = (_as_str(raw.get("league")) or "").upper()
    if tour not in {"ATP", "WTA"}:
        return None
    player_id = _as_str(raw.get("player_key"))
    player_name = _as_str(raw.get("player"))
    rank_s = _as_str(raw.get("place"))
    if not player_id or not player_name or not rank_s:
        return None
    try:
        rank = int(rank_s)
    except ValueError:
        return None
    points: int | None
    points_s = _as_str(raw.get("points"))
    if points_s is None:
        points = None
    else:
        try:
            points = int(points_s)
        except ValueError:
            points = None
    return NormalizedRanking(
        source_provider=PROVIDER_NAME,
        as_of_date=as_of_date,
        tour=tour,
        player=NormalizedPlayer(
            source_provider=PROVIDER_NAME,
            external_player_id=player_id,
            name=player_name,
            tour=tour,
            country=_as_str(raw.get("country")),
        ),
        rank=rank,
        points=points,
    )


def _infer_tour(raw: dict[str, Any]) -> str | None:
    key = _as_str(raw.get("event_type_key"))
    if key in KALSHI_RELEVANT_EVENT_TYPE_KEYS:
        return KALSHI_RELEVANT_EVENT_TYPE_KEYS[key]
    event_type = (_as_str(raw.get("event_type_type")) or "").strip().lower()
    return KALSHI_RELEVANT_EVENT_TYPE_NAMES.get(event_type)


def _winner_side(value: Any) -> str | None:
    text = (_as_str(value) or "").strip().lower()
    if text in {"first player", "first", "1"}:
        return "A"
    if text in {"second player", "second", "2"}:
        return "B"
    return None


def _normalize_set_scores(raw_scores: Any) -> list[dict[str, Any]] | None:
    if not isinstance(raw_scores, list) or not raw_scores:
        return None
    out: list[dict[str, Any]] = []
    for item in raw_scores:
        if not isinstance(item, dict):
            continue
        set_no = _as_str(item.get("score_set"))
        a = _as_str(item.get("score_first"))
        b = _as_str(item.get("score_second"))
        if set_no is None or a is None or b is None:
            continue
        try:
            out.append({"set": int(set_no), "a": int(a), "b": int(b)})
        except ValueError:
            continue
    return out or None


def _parse_season(raw_season: Any, scheduled: datetime) -> int:
    text = _as_str(raw_season)
    if text:
        # "2022" or "2022/2023" — take the leading year.
        match = re.match(r"(\d{4})", text)
        if match:
            return int(match.group(1))
    return scheduled.year


def _parse_event_start(
    event_date: str | None,
    event_time: str | None,
    *,
    timezone_name: str,
) -> datetime | None:
    if not event_date:
        return None
    time_part = event_time or "00:00"
    try:
        naive = datetime.strptime(f"{event_date} {time_part}", "%Y-%m-%d %H:%M")
    except ValueError:
        try:
            naive = datetime.strptime(event_date, "%Y-%m-%d")
        except ValueError:
            return None
    try:
        tz = ZoneInfo(timezone_name) if timezone_name.upper() != "UTC" else timezone.utc
    except Exception:  # noqa: BLE001 - fall back to API default
        tz = DEFAULT_API_TZ
    return naive.replace(tzinfo=tz).astimezone(timezone.utc)


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
