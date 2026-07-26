"""Map BUY entry signals → Kalshi order requests (dry-run by default).

Live POSTs only when ``Settings.live_orders`` is True. Full bankroll /
position-limit enforcement is M7-3; this module wires settings and refuses
the live path when ``live_orders`` is false or ``risk_kill_switch`` is set.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, Protocol

from signals.models import EntrySignal


class SupportsCreateOrder(Protocol):
    def create_order(self, body: dict[str, Any]) -> dict[str, Any]: ...


@dataclass(frozen=True)
class OrderRequest:
    """Internal order intent before Kalshi serialization."""

    ticker: str
    side: str
    count: int
    price: Decimal
    client_order_id: str
    match_id: str | None = None
    contract_outcome: str | None = None
    reason: str | None = None

    def __post_init__(self) -> None:
        if self.count < 1:
            raise ValueError("count must be >= 1")
        if self.side not in ("yes", "no"):
            raise ValueError("side must be 'yes' or 'no'")
        if self.price <= 0 or self.price >= 1:
            raise ValueError("price must be in (0, 1)")

    def to_kalshi_body(self) -> dict[str, Any]:
        """Kalshi V2 create-order body (bid = buy YES)."""
        kalshi_side = "bid" if self.side == "yes" else "ask"
        return {
            "ticker": self.ticker,
            "side": kalshi_side,
            "count": str(self.count),
            "price": f"{self.price:.4f}",
            "time_in_force": "good_till_canceled",
            "self_trade_prevention_type": "taker_at_cross",
            "client_order_id": self.client_order_id,
        }

    def to_payload(self) -> dict[str, Any]:
        return {
            "ticker": self.ticker,
            "side": self.side,
            "count": self.count,
            "price": str(self.price),
            "client_order_id": self.client_order_id,
            "match_id": self.match_id,
            "contract_outcome": self.contract_outcome,
            "reason": self.reason,
            "kalshi_body": self.to_kalshi_body(),
        }


class ExecuteError(RuntimeError):
    """Execution refused or misconfigured (never embeds secrets)."""


def order_request_from_entry_signal(
    signal: EntrySignal,
    *,
    count: int,
    client_order_id: str | None = None,
) -> OrderRequest | None:
    """Map a BUY ``EntrySignal`` to an order request; PASS → None."""
    if not signal.should_enter:
        return None
    edge = signal.edge
    return OrderRequest(
        ticker=edge.market_ticker,
        side="yes",
        count=count,
        price=edge.quote_price,
        client_order_id=client_order_id or str(uuid.uuid4()),
        match_id=edge.match_id,
        contract_outcome=edge.contract_outcome,
        reason=signal.reason,
    )


def submit_orders(
    requests: list[OrderRequest],
    *,
    settings: object,
    kalshi_client: SupportsCreateOrder | None = None,
) -> dict[str, Any]:
    """Dry-run or live-submit order requests under hard live_orders gate.

    Default path (``live_orders=false``) never calls ``create_order`` / POST.
    """
    live = bool(getattr(settings, "live_orders", False))
    kill = bool(getattr(settings, "risk_kill_switch", False))
    max_contracts = int(getattr(settings, "risk_max_contracts", 1))

    if live and kill:
        raise ExecuteError("live path refused: risk_kill_switch is set")

    if not live:
        return {
            "status": "ok",
            "mode": "dry_run",
            "live_orders": False,
            "submitted": 0,
            "orders": [req.to_payload() for req in requests],
            "note": "dry-run only — no Kalshi POST",
        }

    if kalshi_client is None:
        raise ExecuteError("live_orders=true requires a Kalshi client")

    responses: list[dict[str, Any]] = []
    for req in requests:
        if req.count > max_contracts:
            raise ExecuteError(
                f"order count {req.count} exceeds risk_max_contracts={max_contracts}"
            )
        notional = float(req.price) * req.count
        max_notional = float(getattr(settings, "risk_max_notional_dollars", 0.0))
        if notional > max_notional:
            raise ExecuteError(
                f"order notional {notional:.4f} exceeds "
                f"risk_max_notional_dollars={max_notional}"
            )
        body = req.to_kalshi_body()
        responses.append(
            {
                "request": req.to_payload(),
                "response": kalshi_client.create_order(body),
            }
        )

    return {
        "status": "ok",
        "mode": "live",
        "live_orders": True,
        "submitted": len(responses),
        "orders": responses,
    }
