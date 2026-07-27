"""Fail-closed leakage validation for materialized pre-match tennis features."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from datetime import datetime, timezone

from tennis.features.builder import FeatureRow, TennisMatchRecord


class FeatureLeakageError(ValueError):
    """Raised when a feature row contains information unavailable pre-match."""


def validate_feature_rows(
    rows: Iterable[FeatureRow],
    matches: Iterable[TennisMatchRecord],
) -> None:
    """Reject rows whose cutoff or newest source is not strictly pre-start."""
    start_by_match = {
        match.id: _as_utc(match.scheduled_start_at) for match in matches
    }
    for row in rows:
        start_at = start_by_match.get(row.match_id)
        if start_at is None:
            raise FeatureLeakageError(f"unknown match_id {row.match_id}")
        if _as_utc(row.as_of_at) >= start_at:
            raise FeatureLeakageError(
                f"feature {row.match_id} as_of_at must be strictly before "
                "match start"
            )
        if (
            row.max_source_start_at is not None
            and _as_utc(row.max_source_start_at) >= start_at
        ):
            raise FeatureLeakageError(
                f"feature {row.match_id} includes a source at/after match start"
            )


def validate_persisted_feature_records(
    rows: Iterable[Mapping[str, object]],
    start_by_match: Mapping[str, datetime],
) -> None:
    """Validate database-shaped records before persistence."""
    for row in rows:
        match_id = str(row["match_id"])
        start_at = start_by_match.get(match_id)
        if start_at is None:
            raise FeatureLeakageError(f"unknown match_id {match_id}")
        as_of_at = _parse_datetime(row["as_of_at"])
        if as_of_at >= _as_utc(start_at):
            raise FeatureLeakageError(
                f"feature {match_id} as_of_at must be strictly before match start"
            )


def _parse_datetime(value: object) -> datetime:
    if isinstance(value, datetime):
        return _as_utc(value)
    if isinstance(value, str):
        return _as_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    raise FeatureLeakageError(f"invalid feature timestamp {value!r}")


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        raise FeatureLeakageError("feature timestamps must be timezone-aware")
    return value.astimezone(timezone.utc)
