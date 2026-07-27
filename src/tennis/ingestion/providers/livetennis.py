"""LiveTennisAPI provider: fetch history/players and normalize for Supabase.

Docs: https://livetennisapi.com/#endpoints
OpenAPI: https://docs.livetennisapi.com
Base: https://api.livetennisapi.com/api/public/v1
Auth: Authorization: Bearer <key> (or X-API-Key)
"""

from __future__ import annotations

import logging
import re
import time
from datetime import date, datetime, timezone
from typing import Any

import httpx

from tennis.ingestion.models import (
    NormalizedPlayer,
    NormalizedRanking,
    NormalizedTennisMatch,
)

LIVETENNIS_BASE = "https://api.livetennisapi.com/api/public/v1"
PROVIDER_NAME = "livetennis"

# Kalshi-relevant singles (T1-6): ATP/WTA tour + Challenger. API tour filter
# vocabulary is grouped (atp|wta|challenger|itf|juniors); player.tour is more
# granular (challenger_men, etc.). We filter client-side for singles + scope.
KALSHI_TOUR_FILTERS = ("atp", "wta", "challenger")
PAGE_LIMIT = 200
# Rankings have no standings endpoint; /players is "ranked first" but unbounded
# pagination times out on Basic. Cap pages so ATP/WTA top lists still land.
RANKINGS_MAX_PLAYER_PAGES = 5  # 5 * 200 = 1000 player rows scanned
# Transient Cloudflare / peer resets observed during live smoke; retry briefly.
_TRANSIENT_GET_RETRIES = 5
_TRANSIENT_GET_BACKOFF_SECONDS = 2.0

logger = logging.getLogger(__name__)


class LiveTennisProvider:
    """Live HTTP client for LiveTennisAPI (not used in CI)."""

    name = PROVIDER_NAME

    def __init__(
        self,
        api_key: str,
        *,
        client: httpx.Client | None = None,
        timeout_seconds: float = 60.0,
        base_url: str = LIVETENNIS_BASE,
    ) -> None:
        if not api_key.strip():
            raise ValueError("api_key must be non-empty")
        self._api_key = api_key
        self._client = client
        self._owns_client = client is None
        self._timeout = timeout_seconds
        self._base_url = base_url.rstrip("/")

    def close(self) -> None:
        """Close an owned httpx client (no-op when a client was injected)."""
        if self._owns_client and self._client is not None:
            self._client.close()
            self._client = None

    def _ensure_client(self) -> httpx.Client:
        if self._client is None:
            # Reuse one client across pages/chunks — opening a new TLS session
            # per request contributed to intermittent Cloudflare resets.
            self._client = httpx.Client(timeout=self._timeout)
        return self._client

    def fetch_status_matches(self, *, status: str) -> list[NormalizedTennisMatch]:
        """Fetch live or scheduled fixtures via GET /matches?status=…"""
        cleaned = status.strip().lower()
        if not cleaned:
            raise ValueError("status must be non-empty")
        raw_rows = self._paginate("/matches", params={"status": cleaned})
        matches: list[NormalizedTennisMatch] = []
        for raw in raw_rows:
            if not isinstance(raw, dict):
                continue
            normalized = normalize_livetennis_match(raw)
            if normalized is not None:
                matches.append(normalized)
        return matches

    def fetch_matches(
        self,
        *,
        date_start: date,
        date_stop: date,
    ) -> list[NormalizedTennisMatch]:
        if date_stop < date_start:
            raise ValueError("date_stop must be >= date_start")
        # BASIC+: GET /history/matches?from=&to= (completed, newest first).
        # FREE keys get 403 upgrade_required — surface that clearly.
        raw_rows = self._paginate(
            "/history/matches",
            params={
                "from": date_start.isoformat(),
                "to": date_stop.isoformat(),
            },
        )
        matches: list[NormalizedTennisMatch] = []
        for raw in raw_rows:
            if not isinstance(raw, dict):
                continue
            normalized = normalize_livetennis_match(raw)
            if normalized is not None:
                matches.append(normalized)
        return matches

    def fetch_rankings(self, *, tour: str) -> list[NormalizedRanking]:
        """Best-effort rankings from GET /players (ranked first per docs).

        LiveTennisAPI has no dedicated standings endpoint. Player objects carry
        ``ranking`` / ``ranking_points``; list results are "ranked first".
        """
        cleaned = tour.strip().upper()
        if cleaned not in {"ATP", "WTA"}:
            raise ValueError("tour must be ATP or WTA")
        as_of = datetime.now(timezone.utc).date()
        # Page players (ranked first per docs); cap pages to avoid ReadTimeout.
        raw_rows = self._paginate(
            "/players",
            params={},
            max_pages=RANKINGS_MAX_PLAYER_PAGES,
        )
        rankings: list[NormalizedRanking] = []
        seen_ids: set[str] = set()
        for raw in raw_rows:
            if not isinstance(raw, dict):
                continue
            normalized = normalize_livetennis_player_ranking(
                raw, tour=cleaned, as_of_date=as_of
            )
            if normalized is None:
                continue
            pid = normalized.player.external_player_id
            if pid in seen_ids:
                continue
            seen_ids.add(pid)
            rankings.append(normalized)
        rankings.sort(key=lambda r: r.rank)
        return rankings

    def _paginate(
        self,
        path: str,
        *,
        params: dict[str, Any],
        max_pages: int | None = None,
    ) -> list[dict[str, Any]]:
        offset = 0
        out: list[dict[str, Any]] = []
        pages = 0
        while True:
            page_params = {**params, "limit": PAGE_LIMIT, "offset": offset}
            payload = self._get(path, page_params)
            pages += 1
            data = payload.get("data")
            if not isinstance(data, list):
                break
            for item in data:
                if isinstance(item, dict):
                    out.append(item)
            meta = payload.get("meta") if isinstance(payload.get("meta"), dict) else {}
            count = meta.get("count")
            if max_pages is not None and pages >= max_pages:
                break
            if len(data) < PAGE_LIMIT:
                break
            if isinstance(count, int) and offset + len(data) >= count:
                break
            offset += len(data)
            if not data:
                break
        return out

    def _get(self, path: str, params: dict[str, Any] | None = None) -> dict[str, Any]:
        url = f"{self._base_url}{path}"
        headers = {"Authorization": f"Bearer {self._api_key}", "Accept": "application/json"}
        # Never log Authorization. Keep httpx quiet on this path.
        httpx_logger = logging.getLogger("httpx")
        prior_level = httpx_logger.level
        httpx_logger.setLevel(logging.WARNING)
        response: httpx.Response | None = None
        last_exc: Exception | None = None
        try:
            client = self._ensure_client()
            for attempt in range(1, _TRANSIENT_GET_RETRIES + 1):
                try:
                    response = client.get(url, params=params or {}, headers=headers)
                except (httpx.ConnectError, httpx.ReadTimeout, httpx.RemoteProtocolError) as exc:
                    last_exc = exc
                    if attempt >= _TRANSIENT_GET_RETRIES:
                        raise
                    sleep_for = _TRANSIENT_GET_BACKOFF_SECONDS * attempt
                    logger.warning(
                        "LiveTennisAPI transient %s on %s (attempt %s/%s); retry in %.1fs",
                        type(exc).__name__,
                        path,
                        attempt,
                        _TRANSIENT_GET_RETRIES,
                        sleep_for,
                    )
                    time.sleep(sleep_for)
                    # Drop a half-dead connection before retrying.
                    if self._owns_client:
                        client.close()
                        self._client = None
                        client = self._ensure_client()
                    continue

                # Honor 429 Retry-After inside the retry loop (Basic: 60/min).
                if response.status_code == 429 and attempt < _TRANSIENT_GET_RETRIES:
                    retry_after = response.headers.get("Retry-After", "")
                    try:
                        sleep_for = float(retry_after)
                    except (TypeError, ValueError):
                        sleep_for = _TRANSIENT_GET_BACKOFF_SECONDS * attempt
                    sleep_for = max(sleep_for, 1.0) + 1.0
                    logger.warning(
                        "LiveTennisAPI rate limited on %s (attempt %s/%s); retry in %.1fs",
                        path,
                        attempt,
                        _TRANSIENT_GET_RETRIES,
                        sleep_for,
                    )
                    time.sleep(sleep_for)
                    continue
                break
        finally:
            httpx_logger.setLevel(prior_level)

        if response is None:
            assert last_exc is not None
            raise last_exc

        _raise_for_livetennis_status(response)
        payload = response.json()
        if not isinstance(payload, dict):
            raise RuntimeError("unexpected LiveTennisAPI payload shape")
        return payload


def _raise_for_livetennis_status(response: httpx.Response) -> None:
    if response.status_code == 401:
        raise RuntimeError("LiveTennisAPI unauthorized (missing/invalid API key)")
    if response.status_code == 403:
        detail = ""
        try:
            body = response.json()
            if isinstance(body, dict) and body.get("error"):
                detail = str(body["error"])
        except Exception:  # noqa: BLE001
            detail = ""
        raise RuntimeError(
            "LiveTennisAPI upgrade_required"
            f"{f' ({detail})' if detail else ''} — Basic plan needed for history"
        )
    if response.status_code == 429:
        retry = response.headers.get("Retry-After", "")
        raise RuntimeError(
            f"LiveTennisAPI rate limited{f'; retry after {retry}s' if retry else ''}"
        )
    response.raise_for_status()


def normalize_livetennis_match(raw: dict[str, Any]) -> NormalizedTennisMatch | None:
    """Normalize one Match object; skip doubles / ITF / juniors / incomplete."""
    if raw.get("is_doubles") is True:
        return None

    players = raw.get("players")
    if not isinstance(players, dict):
        return None
    p1 = players.get("p1")
    p2 = players.get("p2")
    if not isinstance(p1, dict) or not isinstance(p2, dict):
        return None
    if p1.get("is_doubles_team") or p2.get("is_doubles_team"):
        return None

    tour = _infer_match_tour(raw, p1, p2)
    if tour is None:
        return None

    external_id = _as_str(raw.get("id"))
    player_a_id = _as_str(p1.get("id"))
    player_b_id = _as_str(p2.get("id"))
    player_a_name = _as_str(p1.get("name"))
    player_b_name = _as_str(p2.get("name"))
    if not all([external_id, player_a_id, player_b_id, player_a_name, player_b_name]):
        return None
    if player_a_id == player_b_id:
        return None

    scheduled = _parse_iso_datetime(raw.get("scheduled_time"))
    if scheduled is None:
        return None

    status_raw = _as_str(raw.get("status")) or "unknown"
    event_status = _as_str(raw.get("event_status")) or ""
    status = status_raw.strip().lower() or "unknown"
    status_blob = f"{status} {event_status}".lower()
    is_retirement = bool(re.search(r"retir", status_blob))
    is_walkover = bool(re.search(r"walk.?over|\bw/?o\b", status_blob))

    set_scores = _normalize_set_scores(raw.get("score"))
    winner_side = _winner_side(raw.get("winner"))
    best_of = _best_of(raw.get("format"))
    surface = _as_str(raw.get("surface"))
    tournament = _as_str(raw.get("tournament"))

    return NormalizedTennisMatch(
        source_provider=PROVIDER_NAME,
        external_id=external_id,
        season=scheduled.year,
        scheduled_start_at=scheduled,
        player_a=NormalizedPlayer(
            source_provider=PROVIDER_NAME,
            external_player_id=player_a_id,
            name=player_a_name,
            tour=tour,
            country=_as_str(p1.get("country")),
        ),
        player_b=NormalizedPlayer(
            source_provider=PROVIDER_NAME,
            external_player_id=player_b_id,
            name=player_b_name,
            tour=tour,
            country=_as_str(p2.get("country")),
        ),
        tournament_name=tournament,
        tournament_key=None,
        tour=tour,
        event_type=_event_type_label(tour, p1, p2),
        surface=surface,
        best_of=best_of,
        status=status,
        set_scores=set_scores,
        winner_side=winner_side,
        is_retirement=is_retirement,
        is_walkover=is_walkover,
    )


def normalize_livetennis_player_ranking(
    raw: dict[str, Any],
    *,
    tour: str,
    as_of_date: date,
) -> NormalizedRanking | None:
    """Normalize one Player row into a ranking if tour + rank are present."""
    if raw.get("is_doubles_team") is True:
        return None
    mapped = _map_player_tour(_as_str(raw.get("tour")))
    if mapped != tour:
        return None
    player_id = _as_str(raw.get("id"))
    player_name = _as_str(raw.get("name"))
    rank = raw.get("ranking")
    if not player_id or not player_name or rank is None:
        return None
    try:
        rank_i = int(rank)
    except (TypeError, ValueError):
        return None
    if rank_i < 1:
        return None
    points: int | None
    raw_points = raw.get("ranking_points")
    if raw_points is None:
        points = None
    else:
        try:
            points = int(raw_points)
        except (TypeError, ValueError):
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
        rank=rank_i,
        points=points,
    )


def _infer_match_tour(
    raw: dict[str, Any],
    p1: dict[str, Any],
    p2: dict[str, Any],
) -> str | None:
    """Map LiveTennisAPI tour signals to schema ATP/WTA; drop ITF/juniors."""
    for candidate in (
        _as_str(p1.get("tour")),
        _as_str(p2.get("tour")),
        _as_str(raw.get("tour")),
    ):
        mapped = _map_player_tour(candidate)
        if mapped is not None:
            return mapped
    # Fallback: tournament name heuristics when player.tour is missing.
    tournament = (_as_str(raw.get("tournament")) or "").lower()
    if "challenger" in tournament:
        return "ATP"
    if re.search(r"\bwta\b", tournament):
        return "WTA"
    if re.search(r"\batp\b", tournament):
        return "ATP"
    return None


def _map_player_tour(tour_str: str | None) -> str | None:
    if not tour_str:
        return None
    t = tour_str.strip().lower()
    if "junior" in t or t.startswith("itf") or " itf" in f" {t}":
        return None
    if "challenger" in t:
        if "women" in t or "wta" in t or "girl" in t:
            return "WTA"
        return "ATP"
    if t.startswith("wta") or t == "wta":
        return "WTA"
    if t.startswith("atp") or t == "atp":
        return "ATP"
    return None


def _event_type_label(
    tour: str,
    p1: dict[str, Any],
    p2: dict[str, Any],
) -> str | None:
    for candidate in (_as_str(p1.get("tour")), _as_str(p2.get("tour"))):
        if candidate and "challenger" in candidate.lower():
            return "Challenger Singles"
    if tour == "WTA":
        return "WTA Singles"
    if tour == "ATP":
        return "ATP Singles"
    return None


def _winner_side(value: Any) -> str | None:
    if value is None:
        return None
    try:
        side = int(value)
    except (TypeError, ValueError):
        return None
    if side == 1:
        return "A"
    if side == 2:
        return "B"
    return None


def _best_of(fmt: Any) -> int | None:
    text = (_as_str(fmt) or "").upper()
    if text == "BO3":
        return 3
    if text == "BO5":
        return 5
    return None


def _normalize_set_scores(score: Any) -> list[dict[str, Any]] | None:
    if not isinstance(score, dict):
        return None
    games = score.get("games")
    if not isinstance(games, list) or not games:
        return None
    out: list[dict[str, Any]] = []
    for idx, pair in enumerate(games, start=1):
        if not isinstance(pair, (list, tuple)) or len(pair) < 2:
            continue
        try:
            out.append({"set": idx, "a": int(pair[0]), "b": int(pair[1])})
        except (TypeError, ValueError):
            continue
    return out or None


def _parse_iso_datetime(value: Any) -> datetime | None:
    text = _as_str(value)
    if not text:
        return None
    # Accept trailing Z and offset forms.
    cleaned = text.replace("Z", "+00:00")
    try:
        parsed = datetime.fromisoformat(cleaned)
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=timezone.utc)
    return parsed.astimezone(timezone.utc)


def _as_str(value: Any) -> str | None:
    if value is None:
        return None
    text = str(value).strip()
    return text or None
