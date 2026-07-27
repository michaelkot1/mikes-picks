"""Paper-trade report for tennis signals (T5-3). Binary YES calibration."""

from __future__ import annotations

from dataclasses import dataclass
from math import log
from typing import Sequence

from tennis.signals.models import PositionState
from tennis.signals.paper import PaperSimulationResult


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

    if accepted:
        traded_brier = sum(
            (pos.entry_model_probability - (1.0 if _won(pos) else 0.0)) ** 2
            for pos in accepted
        ) / len(accepted)
        traded_log_loss = sum(
            -log(
                max(
                    1e-12,
                    pos.entry_model_probability
                    if _won(pos)
                    else (1.0 - pos.entry_model_probability),
                )
            )
            for pos in accepted
        ) / len(accepted)
    else:
        traded_brier = float("nan")
        traded_log_loss = float("nan")

    notes = [
        "Paper path only — no live Kalshi order placement (T5-4).",
        "Writes tennis_predictions / tennis_edge_observations / tennis_paper_* only.",
        "Conservative MLS signal defaults reused until tennis thresholds are decided.",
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
        notes=notes,
    )


def empty_paper_report() -> PaperReport:
    """Report shape for an empty ledger (CLI smoke)."""
    return build_paper_report(PaperSimulationResult())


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
