"""Bzzoiro Sports Data (BSD) adapter for MLS fixture history."""

from __future__ import annotations

import logging
import time
from collections.abc import Callable
from datetime import datetime, timezone
from typing import Any

import httpx

from ingestion.models import NormalizedMatch, NormalizedTeam

logger = logging.getLogger(__name__)

PROVIDER_NAME = "bzzoiro"
MLS_LEAGUE_ID = 18
DEFAULT_BASE_URL = "https://sports.bzzoiro.com"
DEFAULT_TIMEOUT_SECONDS = 30.0
DEFAULT_MAX_RETRIES = 3
DEFAULT_PAGE_LIMIT = 200

# Statuses where final/regular-time scores are meaningful to persist.
SCORED_STATUSES = frozenset(
    {
        "finished",
        "aet",
        "penalties",
        "1st_half",
        "2nd_half",
        "halftime",
        "extratime",
        "inprogress",
    }
)
# Statuses where any score fields should be ignored.
NULL_SCORE_STATUSES = frozenset(
    {
        "notstarted",
        "postponed",
        "cancelled",
        "delayed",
    }
)


class BzzoiroError(RuntimeError):
    """Raised when the Bzzoiro Sports API returns an unrecoverable error."""


class BzzoiroProvider:
    """httpx-backed client for Bzzoiro Sports MLS fixtures."""

    name = PROVIDER_NAME

    def __init__(
        self,
        api_key: str,
        *,
        client: httpx.Client | None = None,
        base_url: str = DEFAULT_BASE_URL,
        timeout_seconds: float = DEFAULT_TIMEOUT_SECONDS,
        max_retries: int = DEFAULT_MAX_RETRIES,
        league_id: int = MLS_LEAGUE_ID,
        page_limit: int = DEFAULT_PAGE_LIMIT,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not api_key.strip():
            raise ValueError("api_key must be non-empty")
        if page_limit < 1 or page_limit > 200:
            raise ValueError("page_limit must be between 1 and 200")
        self._api_key = api_key
        self._base_url = base_url.rstrip("/")
        self._timeout_seconds = timeout_seconds
        self._max_retries = max_retries
        self._league_id = league_id
        self._page_limit = page_limit
        self._sleep = sleep
        self._owns_client = client is None
        self._client = client or httpx.Client(
            base_url=self._base_url,
            headers={"Authorization": f"Token {api_key}"},
            timeout=timeout_seconds,
        )
        self._season_id_by_year: dict[int, int] | None = None

    def close(self) -> None:
        if self._owns_client:
            self._client.close()

    def __enter__(self) -> BzzoiroProvider:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def fetch_fixtures(self, seasons: list[int]) -> list[NormalizedMatch]:
        season_ids = self._resolve_season_ids(seasons)
        matches: list[NormalizedMatch] = []
        for year in seasons:
            season_id = season_ids.get(year)
            if season_id is None:
                logger.warning(
                    "No Bzzoiro season_id for MLS year=%s league_id=%s; skipping",
                    year,
                    self._league_id,
                )
                continue
            raw_items = self._fetch_season_pages(year=year, season_id=season_id)
            for item in raw_items:
                normalized = normalize_bzzoiro_event(
                    item,
                    season_year=year,
                    provider=self.name,
                )
                if normalized is not None:
                    matches.append(normalized)
        return matches

    def _resolve_season_ids(self, seasons: list[int]) -> dict[int, int]:
        if self._season_id_by_year is None:
            self._season_id_by_year = self._fetch_season_id_by_year()
        return {
            year: self._season_id_by_year[year]
            for year in seasons
            if year in self._season_id_by_year
        }

    def _fetch_season_id_by_year(self) -> dict[int, int]:
        payload = self._get_json(f"/api/v2/leagues/{self._league_id}/seasons/")
        items = _unwrap_list(payload)
        mapping: dict[int, int] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            year = item.get("year")
            season_id = item.get("id")
            if year is None or season_id is None:
                continue
            mapping[int(year)] = int(season_id)
        logger.info(
            "Resolved Bzzoiro MLS season ids years=%s",
            sorted(mapping),
        )
        return mapping

    def _fetch_season_pages(self, *, year: int, season_id: int) -> list[dict[str, Any]]:
        offset = 0
        items: list[dict[str, Any]] = []
        total: int | None = None
        while True:
            payload = self._get_json(
                "/api/v2/events/",
                params={
                    "league_id": self._league_id,
                    "season_id": season_id,
                    "limit": self._page_limit,
                    "offset": offset,
                },
            )
            page_items = _unwrap_results(payload)
            if total is None and isinstance(payload, dict) and "count" in payload:
                total = int(payload["count"])
            items.extend(page_items)
            if not page_items:
                break
            offset += len(page_items)
            if total is not None and offset >= total:
                break
            if isinstance(payload, dict) and payload.get("next") in (None, ""):
                break
            if len(page_items) < self._page_limit:
                break
        logger.info(
            "Fetched bzzoiro MLS season=%s season_id=%s fixtures=%s",
            year,
            season_id,
            len(items),
        )
        return items

    def _get_json(
        self,
        path: str,
        *,
        params: dict[str, Any] | None = None,
    ) -> Any:
        last_error: Exception | None = None
        for attempt in range(1, self._max_retries + 1):
            try:
                response = self._client.get(path, params=params)
            except httpx.TimeoutException as exc:
                last_error = exc
                self._backoff(attempt, retry_after=None)
                continue
            except httpx.HTTPError as exc:
                last_error = exc
                self._backoff(attempt, retry_after=None)
                continue

            if response.status_code == 429:
                retry_after = response.headers.get("Retry-After")
                last_error = BzzoiroError("rate limited by Bzzoiro Sports API")
                self._backoff(attempt, retry_after=retry_after)
                continue

            if response.status_code >= 500:
                last_error = BzzoiroError(
                    f"Bzzoiro Sports API server error status={response.status_code}"
                )
                self._backoff(attempt, retry_after=None)
                continue

            if response.status_code >= 400:
                raise BzzoiroError(
                    f"Bzzoiro Sports API client error status={response.status_code}"
                )

            return response.json()

        raise BzzoiroError(
            f"exhausted retries for {path}: {last_error}"
        ) from last_error

    def _backoff(self, attempt: int, *, retry_after: str | None) -> None:
        if retry_after is not None:
            try:
                delay = float(retry_after)
            except ValueError:
                delay = float(2 ** (attempt - 1))
        else:
            delay = float(2 ** (attempt - 1))
        logger.warning(
            "Retrying Bzzoiro Sports API request attempt=%s delay_seconds=%s",
            attempt,
            delay,
        )
        self._sleep(delay)


def normalize_bzzoiro_event(
    item: dict[str, Any],
    *,
    season_year: int,
    provider: str = PROVIDER_NAME,
) -> NormalizedMatch | None:
    """Normalize one Bzzoiro event payload, or skip incomplete rows."""

    external_id = item.get("id")
    kickoff_raw = item.get("event_date")
    status_raw = item.get("status")
    home_team_id = item.get("home_team_id")
    away_team_id = item.get("away_team_id")
    home_name = _team_name(item.get("home_team"), item.get("home_team_name"))
    away_name = _team_name(item.get("away_team"), item.get("away_team_name"))

    if external_id is None or not kickoff_raw or not status_raw:
        return None
    if home_team_id is None or away_team_id is None:
        return None
    if not home_name or not away_name:
        return None

    kickoff_at = _parse_utc_datetime(str(kickoff_raw))
    status = str(status_raw).strip().lower()
    home_score, away_score = _extract_scores(
        item.get("home_score"),
        item.get("away_score"),
        status=status,
    )
    venue = _venue_name(item.get("venue"))

    home = NormalizedTeam(
        source_provider=provider,
        external_team_id=str(home_team_id),
        name=home_name,
    )
    away = NormalizedTeam(
        source_provider=provider,
        external_team_id=str(away_team_id),
        name=away_name,
    )
    return NormalizedMatch(
        source_provider=provider,
        external_id=str(external_id),
        season=int(season_year),
        kickoff_at=kickoff_at,
        home_team=home,
        away_team=away,
        venue=venue,
        status=status,
        home_score=home_score,
        away_score=away_score,
    )


def _team_name(primary: Any, fallback: Any = None) -> str | None:
    if isinstance(primary, dict):
        name = primary.get("name") or primary.get("short_name")
        if name:
            return str(name).strip() or None
    if isinstance(primary, str) and primary.strip():
        return primary.strip()
    if isinstance(fallback, str) and fallback.strip():
        return fallback.strip()
    return None


def _venue_name(venue: Any) -> str | None:
    if isinstance(venue, dict):
        name = venue.get("name")
        return str(name).strip() if name else None
    if isinstance(venue, str) and venue.strip():
        return venue.strip()
    return None


def _parse_utc_datetime(value: str) -> datetime:
    normalized = value.replace("Z", "+00:00")
    parsed = datetime.fromisoformat(normalized)
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _extract_scores(
    home: Any,
    away: Any,
    *,
    status: str,
) -> tuple[int | None, int | None]:
    if status in NULL_SCORE_STATUSES:
        return None, None
    if home is None or away is None:
        return None, None
    home_score = int(home)
    away_score = int(away)
    if status in SCORED_STATUSES:
        return home_score, away_score
    return home_score, away_score


def _unwrap_list(payload: Any) -> list[Any]:
    if isinstance(payload, list):
        return payload
    if isinstance(payload, dict):
        for key in ("results", "data", "seasons"):
            value = payload.get(key)
            if isinstance(value, list):
                return value
    raise BzzoiroError("expected a list payload from seasons endpoint")


def _unwrap_results(payload: Any) -> list[dict[str, Any]]:
    if isinstance(payload, list):
        return [item for item in payload if isinstance(item, dict)]
    if isinstance(payload, dict):
        results = payload.get("results")
        if isinstance(results, list):
            return [item for item in results if isinstance(item, dict)]
    raise BzzoiroError("events response must include a results list")
