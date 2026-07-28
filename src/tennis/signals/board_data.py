"""Shared tennis board assembly for CLI + live display (T9-2).

One read path: today slate → mapped markets → latest snapshots → model
predictions → ``TennisBoardRow`` (+ status / set_scores / freshness).
Reuses ``compute_board_edge`` / ``EntryPolicy``; applies T9-6 live-edge
policy so post-kickoff rows never silently BUY.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from typing import Any

from markets.models import MarketSnapshot
from settings import Settings
from tennis.backtest.harness import PredictionRecord
from tennis.features.builder import RankingRecord, TennisMatchRecord
from tennis.features.repository import TennisFeatureRepository
from tennis.markets.models import TennisMarketMatchMapping
from tennis.markets.repository import TennisMarketRepository
from tennis.models.registry import (
    UnknownModelVersionError,
    default_model_version,
    fit_registered_model,
    needs_market_implied,
    needs_rankings,
)
from tennis.models.base import BinaryMatchModel
from tennis.signals.edge import (
    EdgeComputationError,
    compute_board_edge,
    latest_prekickoff_snapshot,
    select_executable_yes_quote,
)
from tennis.signals.entry import EntryPolicy
from tennis.signals.live_edge_policy import (
    MatchPhase,
    apply_live_edge_policy,
    classify_match_phase,
)
from tennis.signals.models import Prediction
from tennis.signals.predict import prediction_from_record
from tennis.signals.report import TennisBoardRow
from tennis.signals.repository import TennisSignalRepository

LIVE_ORDERS_ENABLED = False

_SCOREABLE = frozenset({"scheduled", "upcoming", "live", "in_progress"})
_SCOREABLE_TRAIN_FINISHED = frozenset({"finished", "completed", "retired", "walkover"})

_fitted_model_cache: dict[tuple[Any, ...], BinaryMatchModel] = {}


def clear_fitted_model_cache() -> None:
    """Drop cached fitted models (tests / forced refresh)."""
    _fitted_model_cache.clear()


@dataclass(frozen=True)
class BoardAssemblyResult:
    """Payload shared by CLI board and Streamlit display."""

    rows: list[TennisBoardRow]
    model_version: str
    today: date
    today_only: bool
    finished_train: int
    scheduled_scored: int
    entry_policy: dict[str, float]
    board_computed_at: datetime
    scores_as_of: datetime | None
    quotes_as_of: datetime | None
    persisted: bool = False
    live_orders: bool = False
    tennis_live_orders: bool = False
    note: str = (
        "BUY is an EntryPolicy indicator only — not a trade command. "
        "WATCH = in-play informational (T9-6)."
    )
    extras: dict[str, Any] = field(default_factory=dict)

    def to_payload(self) -> dict[str, Any]:
        buy_count = sum(1 for row in self.rows if row.decision == "BUY")
        watch_count = sum(1 for row in self.rows if row.decision == "WATCH")
        pass_count = sum(1 for row in self.rows if row.decision == "PASS")
        payload: dict[str, Any] = {
            "command": "board",
            "model_version": self.model_version,
            "today": str(self.today),
            "today_only": self.today_only,
            "today_rule": "exact_utc_today" if self.today_only else "all_open",
            "rows": len(self.rows),
            "buy_count": buy_count,
            "watch_count": watch_count,
            "pass_count": pass_count,
            "finished_train": self.finished_train,
            "scheduled_scored": self.scheduled_scored,
            "entry_policy": self.entry_policy,
            "live_orders": self.live_orders,
            "tennis_live_orders": self.tennis_live_orders,
            "persisted": self.persisted,
            "note": self.note,
            "board_computed_at": self.board_computed_at.isoformat(),
            "scores_as_of": (
                self.scores_as_of.isoformat() if self.scores_as_of else None
            ),
            "quotes_as_of": (
                self.quotes_as_of.isoformat() if self.quotes_as_of else None
            ),
            "board": [row.to_dict() for row in self.rows],
        }
        payload.update(self.extras)
        return payload


def assemble_board(
    *,
    client: Any,
    settings: Settings,
    model_version: str | None = None,
    today: date | None = None,
    today_only: bool = True,
    persist: bool = False,
    now: datetime | None = None,
) -> BoardAssemblyResult:
    """Fit model, score today's mapped matches, apply live-edge policy."""
    version = model_version or default_model_version()
    clock = now or datetime.now(timezone.utc)
    if clock.tzinfo is None:
        clock = clock.replace(tzinfo=timezone.utc)
    day = today or clock.date()

    market_repo = TennisMarketRepository(client)
    signal_repo = TennisSignalRepository(client)

    all_matches, max_match_updated_at = _load_all_tennis_matches(client)
    finished = [m for m in all_matches if m.is_finished]

    rankings = _load_rankings_if_needed(client, version)
    implied = _build_implied_map_if_needed(
        client, market_repo, version, day, today_only
    )
    cache_key = _model_cache_key(
        version,
        finished_count=len(finished),
        max_match_updated_at=max_match_updated_at,
        rankings=rankings,
    )
    try:
        model = _fit_model_cached(
            version,
            finished,
            rankings=rankings,
            implied_by_match=implied,
            cache_key=cache_key,
        )
    except UnknownModelVersionError:
        raise

    candidate_matches = market_repo.load_matches(today=day, today_only=today_only)
    if not today_only:
        mapped_ids = {
            str(row["match_id"])
            for row in market_repo.load_mappings()
            if row.get("mapping_status") == "mapped" and row.get("match_id")
        }
        candidate_matches = [m for m in candidate_matches if m.id in mapped_ids]
    today_match_ids = {m.id for m in candidate_matches}

    # Include finished/retired on the slate for display context (suppress BUY).
    display_matches = list(candidate_matches)
    scheduled_for_score = [m for m in display_matches if m.status in _SCOREABLE]
    # Also score finished so policy can show PASS/DONE rows with model P.
    finished_on_slate = [
        m
        for m in display_matches
        if m.status.lower() in _SCOREABLE_TRAIN_FINISHED
        or m.status.lower() in {"retired", "walkover"}
    ]
    score_targets = {m.id: m for m in scheduled_for_score}
    for m in finished_on_slate:
        score_targets.setdefault(m.id, m)

    best_of_by_match = {m.id: m.best_of for m in all_matches}
    scheduled_match_records = {
        m.id: TennisMatchRecord(
            id=m.id,
            season=m.scheduled_start_at.year,
            scheduled_start_at=m.scheduled_start_at,
            player_a_id=m.player_a_id,
            player_b_id=m.player_b_id,
            status=m.status,
            surface=m.surface,
            set_scores=getattr(m, "set_scores", None),
            best_of=best_of_by_match.get(m.id),
        )
        for m in score_targets.values()
    }

    predictions: list[Prediction] = []
    for match_record in scheduled_match_records.values():
        # Only fit-score non-finished for persistence; finished get P for display.
        prob_a = model.predict_proba(match_record)
        if prob_a is None:
            continue
        pred_record = PredictionRecord(
            fold_key="board",
            fold_index=0,
            season=match_record.season,
            match_id=match_record.id,
            scheduled_start_at=match_record.scheduled_start_at,
            prob_a=prob_a,
            outcome_a=0,
        )
        predictions.append(
            prediction_from_record(
                pred_record,
                model_version=model.model_version,
                source_run_key="board",
            )
        )

    persistable = [
        p
        for p in predictions
        if scheduled_match_records[p.match_id].status in _SCOREABLE
    ]
    if persist and persistable:
        signal_repo.upsert_predictions(persistable)

    mappings = [
        _mapping_from_row(row)
        for row in market_repo.load_mappings()
        if row.get("mapping_status") == "mapped"
    ]
    mappings = [m for m in mappings if m.match_id in today_match_ids]

    player_names = _player_display_names(client)
    policy = EntryPolicy.from_settings(settings)

    match_meta = {m.id: m for m in display_matches}
    quotes_as_of: datetime | None = None
    scores_as_of: datetime | None = clock  # refreshed from DB at assemble time

    board_rows: list[TennisBoardRow] = []
    for prediction in sorted(predictions, key=lambda p: (p.kickoff_at, p.match_id)):
        match_row = match_meta.get(prediction.match_id)
        match_record = scheduled_match_records.get(prediction.match_id)
        if match_record is None:
            continue
        player_a_name = player_names.get(
            match_record.player_a_id, match_record.player_a_id[:8]
        )
        player_b_name = player_names.get(
            match_record.player_b_id, match_record.player_b_id[:8]
        )
        kickoff = prediction.kickoff_at.isoformat()
        status = match_row.status if match_row else match_record.status
        set_scores = getattr(match_row, "set_scores", None) if match_row else None
        winner_outcome = _winner_outcome(match_row)

        phase = classify_match_phase(
            now=clock,
            kickoff_at=prediction.kickoff_at,
            status=status,
        )

        match_mappings = [m for m in mappings if m.match_id == prediction.match_id]
        if not match_mappings:
            patched = apply_live_edge_policy(
                phase=phase,
                decision="PASS",
                reason="no_mapped_market",
            )
            board_rows.append(
                TennisBoardRow(
                    match_id=prediction.match_id,
                    player_a=player_a_name,
                    player_b=player_b_name,
                    kickoff_at=kickoff,
                    contract_outcome="—",
                    market_ticker="",
                    model_probability=prediction.p_player_a,
                    break_even=None,
                    edge=None,
                    conservative_edge=None,
                    decision=str(patched["decision"]),
                    reason=str(patched["reason"]),
                    status=status,
                    set_scores=set_scores,
                    policy_phase=str(patched["policy_phase"]),
                    snapshot_observed_at=None,
                    live_break_even=None,
                    tournament_name=getattr(match_row, "tournament_name", None),
                    surface=getattr(match_row, "surface", None),
                    winner_outcome=winner_outcome,
                )
            )
            continue

        for mapping in sorted(match_mappings, key=lambda m: m.contract_outcome or ""):
            row, quote_ts = _board_row_tennis(
                prediction=prediction,
                mapping=mapping,
                market_repo=market_repo,
                settings=settings,
                policy=policy,
                player_a=player_a_name,
                player_b=player_b_name,
                kickoff=kickoff,
                status=status,
                set_scores=set_scores,
                phase=phase,
                now=clock,
                tournament_name=getattr(match_row, "tournament_name", None),
                surface=getattr(match_row, "surface", None),
                winner_outcome=winner_outcome,
            )
            if quote_ts is not None and (
                quotes_as_of is None or quote_ts > quotes_as_of
            ):
                quotes_as_of = quote_ts
            board_rows.append(row)

    return BoardAssemblyResult(
        rows=board_rows,
        model_version=model.model_version,
        today=day,
        today_only=today_only,
        finished_train=len(finished),
        scheduled_scored=len(persistable),
        entry_policy=policy.to_payload(),
        board_computed_at=clock,
        scores_as_of=scores_as_of,
        quotes_as_of=quotes_as_of,
        persisted=bool(persist),
        live_orders=LIVE_ORDERS_ENABLED,
        tennis_live_orders=bool(settings.tennis_live_orders),
    )


def _board_row_tennis(
    *,
    prediction: Prediction,
    mapping: TennisMarketMatchMapping,
    market_repo: TennisMarketRepository,
    settings: Settings,
    policy: EntryPolicy,
    player_a: str,
    player_b: str,
    kickoff: str,
    status: str,
    set_scores: Any,
    phase: MatchPhase,
    now: datetime,
    tournament_name: str | None = None,
    surface: str | None = None,
    winner_outcome: str | None = None,
) -> tuple[TennisBoardRow, datetime | None]:
    del now  # reserved for future staleness heuristics
    snaps = market_repo.load_snapshots_for_ticker(mapping.market_ticker)
    snapshot = latest_prekickoff_snapshot(snaps, kickoff_at=prediction.kickoff_at)
    live_snap = _latest_snapshot(snaps)
    live_be = _break_even_from_snapshot(live_snap)
    quote_ts = None
    if live_snap is not None:
        quote_ts = live_snap.observed_at
    elif snapshot is not None:
        quote_ts = snapshot.observed_at

    uncertainty = float(settings.signal_uncertainty_margin)
    model_p = (
        prediction.probability_for(mapping.contract_outcome)
        if mapping.contract_outcome
        else None
    )

    if snapshot is None:
        patched = apply_live_edge_policy(
            phase=phase,
            decision="PASS",
            reason="no_prekickoff_snapshot",
            live_break_even=live_be,
        )
        return (
            TennisBoardRow(
                match_id=prediction.match_id,
                player_a=player_a,
                player_b=player_b,
                kickoff_at=kickoff,
                contract_outcome=mapping.contract_outcome or "—",
                market_ticker=mapping.market_ticker,
                model_probability=model_p,
                break_even=None,
                edge=None,
                conservative_edge=None,
                decision=str(patched["decision"]),
                reason=str(patched["reason"]),
                status=status,
                set_scores=set_scores,
                policy_phase=str(patched["policy_phase"]),
                snapshot_observed_at=(
                    live_snap.observed_at.isoformat() if live_snap else None
                ),
                live_break_even=live_be,
                tournament_name=tournament_name,
                surface=surface,
                winner_outcome=winner_outcome,
            ),
            quote_ts,
        )

    try:
        edge = compute_board_edge(
            prediction=prediction,
            mapping=mapping,
            snapshot=snapshot,
            uncertainty=uncertainty,
        )
    except EdgeComputationError as exc:
        patched = apply_live_edge_policy(
            phase=phase,
            decision="PASS",
            reason=f"edge_error:{type(exc).__name__}",
            live_break_even=live_be,
        )
        return (
            TennisBoardRow(
                match_id=prediction.match_id,
                player_a=player_a,
                player_b=player_b,
                kickoff_at=kickoff,
                contract_outcome=mapping.contract_outcome or "—",
                market_ticker=mapping.market_ticker,
                model_probability=None,
                break_even=None,
                edge=None,
                conservative_edge=None,
                decision=str(patched["decision"]),
                reason=str(patched["reason"]),
                status=status,
                set_scores=set_scores,
                policy_phase=str(patched["policy_phase"]),
                snapshot_observed_at=snapshot.observed_at.isoformat(),
                live_break_even=live_be,
                tournament_name=tournament_name,
                surface=surface,
                winner_outcome=winner_outcome,
            ),
            quote_ts,
        )

    signal = policy.evaluate(edge)
    raw_decision = "BUY" if signal.should_enter else "PASS"
    patched = apply_live_edge_policy(
        phase=phase,
        decision=raw_decision,
        reason=signal.reason,
        live_break_even=live_be,
    )
    return (
        TennisBoardRow(
            match_id=prediction.match_id,
            player_a=player_a,
            player_b=player_b,
            kickoff_at=kickoff,
            contract_outcome=edge.contract_outcome,
            market_ticker=edge.market_ticker,
            model_probability=edge.model_probability,
            break_even=float(edge.break_even_probability),
            edge=edge.edge,
            conservative_edge=edge.conservative_edge,
            decision=str(patched["decision"]),
            reason=str(patched["reason"]),
            status=status,
            set_scores=set_scores,
            policy_phase=str(patched["policy_phase"]),
            snapshot_observed_at=snapshot.observed_at.isoformat(),
            live_break_even=live_be,
            tournament_name=tournament_name,
            surface=surface,
            winner_outcome=winner_outcome,
        ),
        quote_ts,
    )


def _winner_outcome(match_row: Any) -> str | None:
    """Map a finished match's winner_player_id onto player_a / player_b."""
    if match_row is None:
        return None
    winner = getattr(match_row, "winner_player_id", None)
    if not winner:
        return None
    if str(winner) == str(match_row.player_a_id):
        return "player_a"
    if str(winner) == str(match_row.player_b_id):
        return "player_b"
    return None


def _model_cache_key(
    model_version: str,
    *,
    finished_count: int,
    max_match_updated_at: datetime | None,
    rankings: list[RankingRecord] | None,
) -> tuple[Any, ...]:
    updated_token = (
        max_match_updated_at.isoformat()
        if max_match_updated_at is not None
        else ""
    )
    return (
        model_version,
        finished_count,
        updated_token,
        _rankings_digest(rankings),
    )


def _rankings_digest(rankings: list[RankingRecord] | None) -> str:
    if not rankings:
        return ""
    parts = sorted(
        (
            row.player_id,
            row.as_of_date.isoformat(),
            row.tour,
            str(row.rank),
            row.captured_at.isoformat() if row.captured_at else "",
        )
        for row in rankings
    )
    payload = "|".join(":".join(part for part in row) for row in parts)
    return hashlib.sha256(payload.encode()).hexdigest()


def _fit_model_cached(
    version: str,
    finished: list[TennisMatchRecord],
    *,
    rankings: list[RankingRecord] | None,
    implied_by_match: dict[str, float] | None,
    cache_key: tuple[Any, ...],
) -> BinaryMatchModel:
    cached = _fitted_model_cache.get(cache_key)
    if cached is not None:
        return cached
    model = fit_registered_model(
        version,
        finished,
        rankings=rankings,
        implied_by_match=implied_by_match,
    )
    _fitted_model_cache[cache_key] = model
    return model


def _latest_snapshot(snapshots: list[MarketSnapshot]) -> MarketSnapshot | None:
    if not snapshots:
        return None
    return max(snapshots, key=lambda snap: snap.observed_at)


def _break_even_from_snapshot(snapshot: MarketSnapshot | None) -> float | None:
    if snapshot is None:
        return None
    quote = select_executable_yes_quote(snapshot)
    if quote is None:
        return None
    return float(quote.break_even)


def _load_rankings_if_needed(
    client: Any, model_version: str
) -> list[RankingRecord] | None:
    if not needs_rankings(model_version):
        return None
    return TennisFeatureRepository(client).load_rankings()


def _build_implied_map_if_needed(
    client: Any,
    market_repo: TennisMarketRepository,
    model_version: str,
    today: date,
    today_only: bool,
) -> dict[str, float] | None:
    del client
    if not needs_market_implied(model_version):
        return None
    # Best-effort: player_a YES ask → P(A); player_b YES → complement.
    # Sparse / missing quotes → predict_proba returns None (harness skip).
    from tennis.markets.implied import binary_implied_player_a_wins, snapshot_implied_yes

    implied: dict[str, float] = {}
    matches = {
        m.id: m for m in market_repo.load_matches(today=today, today_only=today_only)
    }
    for row in market_repo.load_mappings():
        if row.get("mapping_status") != "mapped":
            continue
        match_id = row.get("match_id")
        ticker = row.get("market_ticker")
        outcome = row.get("contract_outcome")
        if not match_id or not ticker or match_id not in matches:
            continue
        # Prefer an existing player_a estimate; don't overwrite with player_b.
        if str(match_id) in implied and outcome != "player_a":
            continue
        match = matches[str(match_id)]
        snaps = market_repo.load_snapshots_for_ticker(str(ticker))
        snap = latest_prekickoff_snapshot(snaps, kickoff_at=match.scheduled_start_at)
        if snap is None:
            continue
        try:
            if outcome == "player_a":
                p = binary_implied_player_a_wins(snap)
                if p is not None:
                    implied[str(match_id)] = float(p)
            elif outcome == "player_b":
                pb = snapshot_implied_yes(snap)
                if pb is not None:
                    implied[str(match_id)] = float(1.0 - float(pb))
        except Exception:  # noqa: BLE001 - skip unusable implied
            continue
    return implied


def _load_all_tennis_matches(
    client: Any,
) -> tuple[list[TennisMatchRecord], datetime | None]:
    rows: list[dict[str, Any]] = []
    start = 0
    page = 1000
    while True:
        result = (
            client.table("tennis_matches")
            .select("*")
            .range(start, start + page - 1)
            .execute()
        )
        batch = list(getattr(result, "data", None) or [])
        rows.extend(batch)
        if len(batch) < page:
            break
        start += page
    max_updated: datetime | None = None
    for row in rows:
        updated_raw = row.get("updated_at")
        if not updated_raw:
            continue
        updated = _parse_dt_safe(updated_raw)
        if max_updated is None or updated > max_updated:
            max_updated = updated
    records = [
        TennisMatchRecord(
            id=str(row["id"]),
            season=int(
                row.get("season") or _parse_dt_safe(row["scheduled_start_at"]).year
            ),
            scheduled_start_at=_parse_dt_safe(row["scheduled_start_at"]),
            player_a_id=str(row["player_a_id"]),
            player_b_id=str(row["player_b_id"]),
            status=str(row.get("status") or "unknown"),
            surface=row.get("surface"),
            set_scores=row.get("set_scores"),
            winner_player_id=(
                str(row["winner_player_id"]) if row.get("winner_player_id") else None
            ),
            is_retirement=bool(row.get("is_retirement") or False),
            is_walkover=bool(row.get("is_walkover") or False),
            best_of=_optional_int(row.get("best_of")),
        )
        for row in rows
    ]
    return records, max_updated


def _player_display_names(client: Any) -> dict[str, str]:
    names: dict[str, str] = {}
    start = 0
    page = 1000
    while True:
        result = (
            client.table("tennis_player_aliases")
            .select("player_id,name")
            .range(start, start + page - 1)
            .execute()
        )
        batch = list(getattr(result, "data", None) or [])
        for row in batch:
            pid = str(row["player_id"])
            name = str(row.get("name") or "")
            if not name:
                continue
            existing = names.get(pid)
            if existing is None or len(name) < len(existing):
                names[pid] = name
        if len(batch) < page:
            break
        start += page
    return names


def _mapping_from_row(row: dict[str, Any]) -> TennisMarketMatchMapping:
    candidates = row.get("candidate_match_ids") or []
    return TennisMarketMatchMapping(
        market_ticker=str(row["market_ticker"]),
        mapping_status=row["mapping_status"],  # type: ignore[arg-type]
        series_ticker=row.get("series_ticker"),
        match_id=str(row["match_id"]) if row.get("match_id") else None,
        contract_type=row.get("contract_type"),
        contract_outcome=row.get("contract_outcome"),  # type: ignore[arg-type]
        candidate_match_ids=tuple(str(x) for x in candidates),
        mapping_note=row.get("mapping_note"),
        is_primary=True,
    )


def _optional_int(value: Any) -> int | None:
    if value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _parse_dt_safe(value: Any) -> datetime:
    if isinstance(value, datetime):
        if value.tzinfo is None:
            return value.replace(tzinfo=timezone.utc)
        return value
    text = str(value).replace("Z", "+00:00")
    dt = datetime.fromisoformat(text)
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt
