"""Adapters from walk-forward backtest records → tennis Prediction rows.

As-of rule: ``predicted_at`` is strictly before match start
(``scheduled_start_at - 1µs``) so pre-match edge/paper never leak in-match
information.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone

from tennis.backtest.harness import PredictionRecord
from tennis.signals.models import Prediction

# Preferred first paper window model (Elo over rank; see go/no-go).
DEFAULT_PAPER_MODEL_VERSION = "tennis-elo-career-v1"


def prediction_from_record(
    record: PredictionRecord,
    *,
    model_version: str,
    feature_set_version: str | None = None,
    source_run_key: str | None = None,
    uncertainty: float | None = None,
) -> Prediction:
    """Convert a binary walk-forward ``PredictionRecord`` into a Prediction."""
    kickoff = record.scheduled_start_at
    if kickoff.tzinfo is None:
        raise ValueError("scheduled_start_at must be timezone-aware")
    predicted_at = kickoff - timedelta(microseconds=1)
    p_a = float(record.prob_a)
    if not 0.0 <= p_a <= 1.0:
        raise ValueError(f"prob_a must be in [0, 1], got {p_a}")
    return Prediction(
        match_id=record.match_id,
        model_version=model_version,
        predicted_at=predicted_at,
        kickoff_at=kickoff,
        p_player_a=p_a,
        p_player_b=1.0 - p_a,
        uncertainty_player_a=uncertainty,
        uncertainty_player_b=uncertainty,
        fold_key=record.fold_key,
        fold_index=record.fold_index,
        feature_set_version=feature_set_version,
        source_run_key=source_run_key,
    )


def predictions_from_records(
    records: list[PredictionRecord] | tuple[PredictionRecord, ...],
    *,
    model_version: str,
    feature_set_version: str | None = None,
    source_run_key: str | None = None,
    uncertainty: float | None = None,
) -> list[Prediction]:
    return [
        prediction_from_record(
            record,
            model_version=model_version,
            feature_set_version=feature_set_version,
            source_run_key=source_run_key,
            uncertainty=uncertainty,
        )
        for record in records
    ]


def prediction_from_row(row: dict[str, object]) -> Prediction:
    """Hydrate a Prediction from a ``tennis_predictions`` row."""
    return Prediction(
        match_id=str(row["match_id"]),
        model_version=str(row["model_version"]),
        predicted_at=_parse_dt(row["predicted_at"]),
        kickoff_at=_parse_dt(row["kickoff_at"]),
        p_player_a=float(row["p_player_a"]),  # type: ignore[arg-type]
        p_player_b=float(row["p_player_b"]),  # type: ignore[arg-type]
        uncertainty_player_a=_optional_float(row.get("uncertainty_player_a")),
        uncertainty_player_b=_optional_float(row.get("uncertainty_player_b")),
        fold_key=str(row["fold_key"]) if row.get("fold_key") else None,
        fold_index=int(row["fold_index"]) if row.get("fold_index") is not None else None,  # type: ignore[arg-type]
        feature_set_version=(
            str(row["feature_set_version"]) if row.get("feature_set_version") else None
        ),
        source_run_key=str(row["source_run_key"]) if row.get("source_run_key") else None,
        id=str(row["id"]) if row.get("id") else None,
    )


def _optional_float(value: object) -> float | None:
    if value is None:
        return None
    return float(value)  # type: ignore[arg-type]


def _parse_dt(value: object) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
    if not isinstance(value, str):
        raise ValueError(f"expected ISO timestamp, got {value!r}")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))
