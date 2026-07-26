"""Paper-trade report + human-readable MLS decision board (M6)."""

from __future__ import annotations

import csv
import io
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Sequence

from backtest.metrics import (
    expected_calibration_error,
    log_loss,
    multiclass_brier,
    reliability_table,
    summarize,
)
from models.base import Probabilities
from signals.models import PositionState
from signals.paper import PaperSimulationResult


@dataclass(frozen=True)
class BoardRow:
    """One contract line on the MLS decision board."""

    match_id: str
    home_team: str
    away_team: str
    kickoff_at: str
    contract_outcome: str
    market_ticker: str
    p_home: float
    p_draw: float
    p_away: float
    model_probability: float | None
    break_even: float | None
    edge: float | None
    conservative_edge: float | None
    decision: str  # BUY | PASS
    reason: str

    def to_dict(self) -> dict[str, object]:
        return {
            "match_id": self.match_id,
            "home_team": self.home_team,
            "away_team": self.away_team,
            "kickoff_at": self.kickoff_at,
            "contract_outcome": self.contract_outcome,
            "market_ticker": self.market_ticker,
            "p_home": self.p_home,
            "p_draw": self.p_draw,
            "p_away": self.p_away,
            "model_probability": self.model_probability,
            "break_even": self.break_even,
            "edge": self.edge,
            "conservative_edge": self.conservative_edge,
            "decision": self.decision,
            "reason": self.reason,
        }


_BOARD_COLUMNS = (
    "match_id",
    "home_team",
    "away_team",
    "kickoff_at",
    "contract_outcome",
    "market_ticker",
    "p_home",
    "p_draw",
    "p_away",
    "model_probability",
    "break_even",
    "edge",
    "conservative_edge",
    "decision",
    "reason",
)


def format_board_table(rows: Sequence[BoardRow]) -> str:
    """Compact fixed-width table for stderr / terminal viewing."""
    if not rows:
        return "(no board rows)"
    headers = (
        "kickoff",
        "match",
        "side",
        "model",
        "b/e",
        "edge",
        "c_edge",
        "dec",
        "reason",
    )
    lines = [
        f"{headers[0]:<20} {headers[1]:<28} {headers[2]:<5} "
        f"{headers[3]:>6} {headers[4]:>6} {headers[5]:>7} {headers[6]:>7} "
        f"{headers[7]:<4} {headers[8]}"
    ]
    for row in rows:
        match_label = f"{row.home_team} vs {row.away_team}"
        if len(match_label) > 28:
            match_label = match_label[:25] + "..."
        model_s = (
            f"{row.model_probability:.3f}" if row.model_probability is not None else "—"
        )
        be_s = f"{row.break_even:.3f}" if row.break_even is not None else "—"
        edge_s = f"{row.edge:+.3f}" if row.edge is not None else "—"
        cedge_s = (
            f"{row.conservative_edge:+.3f}"
            if row.conservative_edge is not None
            else "—"
        )
        lines.append(
            f"{row.kickoff_at:<20} {match_label:<28} {row.contract_outcome:<5} "
            f"{model_s:>6} {be_s:>6} {edge_s:>7} {cedge_s:>7} "
            f"{row.decision:<4} {row.reason}"
        )
    return "\n".join(lines)


def write_board_csv(rows: Sequence[BoardRow], path: str | Path) -> str:
    """Write board rows to CSV; returns the resolved path string."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=_BOARD_COLUMNS)
        writer.writeheader()
        for row in rows:
            writer.writerow(row.to_dict())
    return str(target)


def board_csv_string(rows: Sequence[BoardRow]) -> str:
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=_BOARD_COLUMNS)
    writer.writeheader()
    for row in rows:
        writer.writerow(row.to_dict())
    return buffer.getvalue()


@dataclass(frozen=True)
class PaperReport:
    trades: int
    accepted_entries: int
    rejected_fills: int
    entry_signals_fired: int
    net_pnl: float
    roi: float
    hit_rate: float
    max_drawdown: float
    hold_to_settlement_net_pnl: float
    exit_vs_hold_pnl_delta: float
    traded_edge_brier: float
    traded_edge_log_loss: float
    traded_edge_ece: float
    reliability: dict[str, list[dict[str, float]]]
    notes: list[str]

    def to_payload(self) -> dict[str, object]:
        return {
            "trades": self.trades,
            "accepted_entries": self.accepted_entries,
            "rejected_fills": self.rejected_fills,
            "entry_signals_fired": self.entry_signals_fired,
            "net_pnl": self.net_pnl,
            "roi": self.roi,
            "hit_rate": self.hit_rate,
            "max_drawdown": self.max_drawdown,
            "hold_to_settlement_net_pnl": self.hold_to_settlement_net_pnl,
            "exit_vs_hold_pnl_delta": self.exit_vs_hold_pnl_delta,
            "traded_edge_brier": self.traded_edge_brier,
            "traded_edge_log_loss": self.traded_edge_log_loss,
            "traded_edge_ece": self.traded_edge_ece,
            "reliability": self.reliability,
            "notes": self.notes,
        }


def build_paper_report(result: PaperSimulationResult) -> PaperReport:
    accepted = [
        pos
        for pos in result.positions
        if pos.status in {"exited", "settled"} and pos.realized_pnl is not None
    ]
    rejected = sum(1 for pos in result.positions if pos.status == "rejected")
    pnls = [float(pos.realized_pnl or 0) for pos in accepted]
    net = sum(pnls)
    stakes = [
        float((pos.entry_price + pos.entry_fee) * pos.contracts) for pos in accepted
    ]
    stake_total = sum(stakes) or 1.0
    hits = sum(1 for pnl in pnls if pnl > 0)
    hold_pnls = [
        float(pos.held_to_settlement_pnl)
        for pos in accepted
        if pos.held_to_settlement_pnl is not None
    ]
    hold_net = sum(hold_pnls) if hold_pnls else 0.0

    # Binary calibration of traded edges: treat model_probability as YES prob.
    probs: list[Probabilities] = []
    outcomes: list[int] = []
    for pos in accepted:
        # Encode as degenerate 1X2 with mass on the traded outcome.
        idx = {"home": 0, "draw": 1, "away": 2}[pos.contract_outcome]
        vec = [1e-4, 1e-4, 1e-4]
        vec[idx] = max(pos.entry_model_probability, 1e-4)
        total = sum(vec)
        probs.append((vec[0] / total, vec[1] / total, vec[2] / total))
        # Realized YES if settlement matched (or exit does not reveal — use hold).
        if pos.settlement_outcome is not None:
            outcomes.append(idx if pos.settlement_outcome == pos.contract_outcome else (idx + 1) % 3)
        elif pos.held_to_settlement_pnl is not None:
            outcomes.append(idx if float(pos.held_to_settlement_pnl) > 0 else (idx + 1) % 3)
        else:
            outcomes.append(idx if float(pos.realized_pnl or 0) > 0 else (idx + 1) % 3)

    if probs:
        summary = summarize(probs, outcomes)
        ece = expected_calibration_error(probs, outcomes)
        reliability = reliability_table(probs, outcomes)
        # Prefer binary Brier on the traded contract when possible.
        binary_brier = sum(
            (pos.entry_model_probability - (1.0 if _won(pos) else 0.0)) ** 2
            for pos in accepted
        ) / len(accepted)
        traded_brier = binary_brier
        traded_log_loss = summary.log_loss
    else:
        traded_brier = float("nan")
        traded_log_loss = float("nan")
        ece = float("nan")
        reliability = {}

    notes = [
        "Paper path only — no live Kalshi order placement.",
        "Conservative defaults; owner go/no-go thresholds not yet in SPEC.md.",
    ]
    return PaperReport(
        trades=len(accepted),
        accepted_entries=len(accepted),
        rejected_fills=result.fills_rejected + rejected,
        entry_signals_fired=result.entry_signals_fired,
        net_pnl=net,
        roi=net / stake_total,
        hit_rate=(hits / len(accepted)) if accepted else float("nan"),
        max_drawdown=_max_drawdown(pnls),
        hold_to_settlement_net_pnl=hold_net,
        exit_vs_hold_pnl_delta=net - hold_net,
        traded_edge_brier=traded_brier,
        traded_edge_log_loss=traded_log_loss,
        traded_edge_ece=ece,
        reliability=reliability,
        notes=notes,
    )


def _won(pos: PositionState) -> bool:
    if pos.settlement_outcome is not None:
        return pos.settlement_outcome == pos.contract_outcome
    if pos.held_to_settlement_pnl is not None:
        return float(pos.held_to_settlement_pnl) > 0
    return float(pos.realized_pnl or 0) > 0


def _max_drawdown(pnls: Sequence[float]) -> float:
    if not pnls:
        return 0.0
    equity = 0.0
    peak = 0.0
    max_dd = 0.0
    for pnl in pnls:
        equity += pnl
        peak = max(peak, equity)
        max_dd = min(max_dd, equity - peak)
    return float(max_dd)
