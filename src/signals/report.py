"""Paper-trade report: P&L, ROI, calibration of traded edges, hold benchmark."""

from __future__ import annotations

from dataclasses import dataclass
from decimal import Decimal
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
