"""Score all persisted tennis predictions vs finished match outcomes (T8-5).

Unlike ``report`` (accepted paper trades only), this joins
``tennis_predictions`` → finished ``tennis_matches`` and optionally
compares to fee-adjusted Kalshi mid from pre-kickoff snapshots.

Demo framing (T-M8): Career Elo vs market mid; prefer Brier / log loss
and calibration vs market over raw accuracy. Paper path only.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, timezone
from math import log
from typing import Any, Iterable, Mapping, Sequence

from markets.models import MarketSnapshot
from tennis.markets.implied import binary_implied_player_a_wins
from tennis.signals.edge import latest_prekickoff_snapshot
from tennis.signals.predict import prediction_from_row


@dataclass(frozen=True)
class ScoredPrediction:
    """One prediction joined to a finished match (+ optional market mid)."""

    match_id: str
    model_version: str
    kickoff_at: datetime
    predicted_at: datetime
    p_player_a: float
    outcome_a: int  # 1 if player_a won, else 0
    market_mid_a: float | None
    winner_player_id: str | None

    def to_dict(self) -> dict[str, object]:
        return {
            "match_id": self.match_id,
            "model_version": self.model_version,
            "kickoff_at": self.kickoff_at.isoformat(),
            "predicted_at": self.predicted_at.isoformat(),
            "p_player_a": self.p_player_a,
            "outcome_a": self.outcome_a,
            "market_mid_a": self.market_mid_a,
            "winner_player_id": self.winner_player_id,
            "model_brier": _brier(self.p_player_a, self.outcome_a),
            "model_log_loss": _log_loss(self.p_player_a, self.outcome_a),
            "market_brier": (
                _brier(self.market_mid_a, self.outcome_a)
                if self.market_mid_a is not None
                else None
            ),
            "market_log_loss": (
                _log_loss(self.market_mid_a, self.outcome_a)
                if self.market_mid_a is not None
                else None
            ),
        }


@dataclass(frozen=True)
class PredictionReviewSummary:
    n_predictions: int
    n_scored: int
    n_skipped_unfinished: int
    n_with_market_mid: int
    model_brier: float | None
    model_log_loss: float | None
    market_brier: float | None
    market_log_loss: float | None
    model_minus_market_brier: float | None
    day: str | None
    model_version: str | None
    notes: tuple[str, ...]

    def to_payload(self) -> dict[str, object]:
        return {
            "n_predictions": self.n_predictions,
            "n_scored": self.n_scored,
            "n_skipped_unfinished": self.n_skipped_unfinished,
            "n_with_market_mid": self.n_with_market_mid,
            "model_brier": self.model_brier,
            "model_log_loss": self.model_log_loss,
            "market_brier": self.market_brier,
            "market_log_loss": self.market_log_loss,
            "model_minus_market_brier": self.model_minus_market_brier,
            "day": self.day,
            "model_version": self.model_version,
            "notes": list(self.notes),
        }


def score_prediction_rows(
    prediction_rows: Sequence[Mapping[str, Any]],
    match_rows: Sequence[Mapping[str, Any]],
    *,
    day: date | None = None,
    model_version: str | None = None,
    market_mid_by_match: Mapping[str, float] | None = None,
) -> tuple[list[ScoredPrediction], PredictionReviewSummary]:
    """Join predictions to finished matches and aggregate Brier / log loss.

    ``market_mid_by_match`` maps match_id → fee-adjusted P(player_a wins).
    Predictions for unfinished / unknown-outcome matches are skipped.
    When ``day`` is set, keep rows whose kickoff UTC date equals ``day``.
    """
    matches_by_id = {str(row["id"]): row for row in match_rows}
    mids = dict(market_mid_by_match or {})

    scored: list[ScoredPrediction] = []
    skipped_unfinished = 0
    considered = 0

    for row in prediction_rows:
        if model_version and str(row.get("model_version")) != model_version:
            continue
        prediction = prediction_from_row(dict(row))
        if day is not None:
            kickoff_day = prediction.kickoff_at.astimezone(timezone.utc).date()
            if kickoff_day != day:
                continue
        considered += 1
        match = matches_by_id.get(prediction.match_id)
        if match is None:
            skipped_unfinished += 1
            continue
        outcome = _outcome_a(match)
        if outcome is None:
            skipped_unfinished += 1
            continue
        winner = match.get("winner_player_id")
        scored.append(
            ScoredPrediction(
                match_id=prediction.match_id,
                model_version=prediction.model_version,
                kickoff_at=prediction.kickoff_at,
                predicted_at=prediction.predicted_at,
                p_player_a=prediction.p_player_a,
                outcome_a=outcome,
                market_mid_a=mids.get(prediction.match_id),
                winner_player_id=str(winner) if winner else None,
            )
        )

    summary = summarize_scored(
        scored,
        n_predictions=considered,
        n_skipped_unfinished=skipped_unfinished,
        day=day.isoformat() if day else None,
        model_version=model_version,
    )
    return scored, summary


def summarize_scored(
    scored: Sequence[ScoredPrediction],
    *,
    n_predictions: int | None = None,
    n_skipped_unfinished: int = 0,
    day: str | None = None,
    model_version: str | None = None,
) -> PredictionReviewSummary:
    n = len(scored)
    with_mid = [s for s in scored if s.market_mid_a is not None]
    model_brier = _mean(_brier(s.p_player_a, s.outcome_a) for s in scored) if n else None
    model_ll = (
        _mean(_log_loss(s.p_player_a, s.outcome_a) for s in scored) if n else None
    )
    market_brier = (
        _mean(_brier(s.market_mid_a, s.outcome_a) for s in with_mid)  # type: ignore[arg-type]
        if with_mid
        else None
    )
    market_ll = (
        _mean(_log_loss(s.market_mid_a, s.outcome_a) for s in with_mid)  # type: ignore[arg-type]
        if with_mid
        else None
    )
    delta = None
    if model_brier is not None and market_brier is not None and with_mid:
        # Compare model vs market on the same mid-available subset.
        model_on_mid = _mean(
            _brier(s.p_player_a, s.outcome_a) for s in with_mid
        )
        delta = (
            None
            if model_on_mid is None
            else model_on_mid - market_brier
        )
    notes = (
        "Scores ALL persisted predictions vs finished outcomes — not only accepted paper trades.",
        "Negative model_minus_market_brier means model beat market mid on Brier (lower is better).",
        "Paper / research path only — tennis_live_orders stays false.",
    )
    return PredictionReviewSummary(
        n_predictions=n_predictions if n_predictions is not None else n,
        n_scored=n,
        n_skipped_unfinished=n_skipped_unfinished,
        n_with_market_mid=len(with_mid),
        model_brier=model_brier,
        model_log_loss=model_ll,
        market_brier=market_brier,
        market_log_loss=market_ll,
        model_minus_market_brier=delta,
        day=day,
        model_version=model_version,
        notes=notes,
    )


def market_mids_from_snapshots(
    *,
    mappings: Sequence[Mapping[str, Any]],
    snapshots_by_ticker: Mapping[str, Sequence[MarketSnapshot]],
    kickoff_by_match: Mapping[str, datetime],
) -> dict[str, float]:
    """Fee-adjusted P(player_a) from player_a-side pre-kickoff snapshots."""
    out: dict[str, float] = {}
    for row in mappings:
        if row.get("mapping_status") != "mapped":
            continue
        if row.get("contract_outcome") != "player_a":
            continue
        match_id = row.get("match_id")
        ticker = row.get("market_ticker")
        if not match_id or not ticker:
            continue
        kickoff = kickoff_by_match.get(str(match_id))
        if kickoff is None:
            continue
        snaps = list(snapshots_by_ticker.get(str(ticker), ()))
        snapshot = latest_prekickoff_snapshot(snaps, kickoff_at=kickoff)
        implied = binary_implied_player_a_wins(snapshot)
        if implied is None:
            continue
        out[str(match_id)] = float(implied)
    return out


def _outcome_a(match: Mapping[str, Any]) -> int | None:
    """Return 1/0 for player_a win when a winner is known; else None."""
    winner = match.get("winner_player_id")
    player_a = match.get("player_a_id")
    if not winner or not player_a:
        return None
    return 1 if str(winner) == str(player_a) else 0


def _brier(prob: float, outcome: int) -> float:
    return (float(prob) - float(outcome)) ** 2


def _log_loss(prob: float, outcome: int) -> float:
    p = min(max(float(prob), 1e-12), 1.0 - 1e-12)
    return -log(p if outcome == 1 else (1.0 - p))


def _mean(values: Iterable[float]) -> float | None:
    vals = list(values)
    if not vals:
        return None
    return sum(vals) / len(vals)
