from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import httpx

from markets.kalshi import KalshiHistoricalClient
from markets.models import (
    MarketMatchMapping,
    MarketSnapshot,
    latest_snapshot_before,
    snapshots_strictly_before,
)
from markets.repository import MarketRepository

UTC = timezone.utc


def test_historical_client_normalizes_fixed_point_candlestick() -> None:
    end_ts = int(datetime(2025, 3, 8, 19, tzinfo=UTC).timestamp())

    def handler(request: httpx.Request) -> httpx.Response:
        # Live partition first; fall back to historical when absent.
        if request.url.path.endswith("/markets/KXMLS-TEST/candlesticks") and (
            "/historical/" not in request.url.path
        ):
            return httpx.Response(404, json={"error": "not_found"})
        assert request.url.path.endswith(
            "/historical/markets/KXMLS-TEST/candlesticks"
        )
        assert request.url.params["period_interval"] == "60"
        return httpx.Response(
            200,
            json={
                "ticker": "KXMLS-TEST",
                "candlesticks": [
                    {
                        "end_period_ts": end_ts,
                        "yes_bid": {
                            "open": "0.40",
                            "high": "0.50",
                            "low": "0.39",
                            "close": "0.48",
                        },
                        "yes_ask": {
                            "open": "0.44",
                            "high": "0.54",
                            "low": "0.43",
                            "close": "0.52",
                        },
                        "price": {
                            "open": "0.42",
                            "high": "0.51",
                            "low": "0.41",
                            "close": "0.49",
                            "mean": "0.47",
                            "previous": None,
                        },
                        "volume": "10.00",
                        "open_interest": "20.00",
                    }
                ],
            },
        )

    http = httpx.Client(
        base_url="https://example.test/trade-api/v2",
        transport=httpx.MockTransport(handler),
    )
    snapshots = KalshiHistoricalClient(client=http).fetch_candlesticks(
        ticker="KXMLS-TEST",
        start_at=datetime(2025, 3, 1, tzinfo=UTC),
        end_at=datetime(2025, 3, 8, 19, tzinfo=UTC),
        interval_minutes=60,
        match_id="match-1",
    )

    assert len(snapshots) == 1
    assert snapshots[0].yes_bid_close == Decimal("0.48")
    assert snapshots[0].price_close == Decimal("0.49")
    assert snapshots[0].period_end_at == datetime(2025, 3, 8, 19, tzinfo=UTC)


def test_selection_excludes_interval_ending_at_or_after_kickoff() -> None:
    kickoff = datetime(2025, 3, 8, 20, tzinfo=UTC)
    snapshots = [
        make_snapshot(kickoff - timedelta(hours=1)),
        make_snapshot(kickoff),
        make_snapshot(kickoff + timedelta(hours=1)),
    ]

    eligible = snapshots_strictly_before(snapshots, kickoff)

    assert [row.period_end_at for row in eligible] == [
        kickoff - timedelta(hours=1)
    ]
    assert latest_snapshot_before(snapshots, kickoff) == eligible[0]


def test_repository_rerun_preserves_append_only_snapshot() -> None:
    client = FakeClient()
    repository = MarketRepository(client)
    mapping = MarketMatchMapping(
        market_ticker="KXMLS-TEST",
        mapping_status="mapped",
        match_id="match-1",
    )
    snapshot = make_snapshot(
        datetime(2025, 3, 8, 19, tzinfo=UTC),
        match_id="match-1",
    )

    repository.append_snapshots([snapshot], mapping=mapping)
    repository.append_snapshots([snapshot], mapping=mapping)

    assert len(client.rows["market_match_mappings"]) == 1
    assert len(client.rows["market_snapshots"]) == 1


def test_ambiguous_mapping_cannot_silently_attach_a_match() -> None:
    try:
        MarketMatchMapping(
            market_ticker="KXMLS-TEST",
            mapping_status="ambiguous",
            match_id="guessed-match",
            candidate_match_ids=("candidate-1", "candidate-2"),
        )
    except ValueError as exc:
        assert "only mapped markets" in str(exc)
    else:
        raise AssertionError("ambiguous mapping accepted a guessed match")


def make_snapshot(
    end_at: datetime,
    *,
    match_id: str | None = None,
) -> MarketSnapshot:
    return MarketSnapshot(
        market_ticker="KXMLS-TEST",
        match_id=match_id,
        period_start_at=end_at - timedelta(hours=1),
        period_end_at=end_at,
        interval_minutes=60,
        yes_bid_close=Decimal("0.48"),
        yes_ask_close=Decimal("0.52"),
        price_open=Decimal("0.45"),
        price_high=Decimal("0.50"),
        price_low=Decimal("0.44"),
        price_close=Decimal("0.49"),
        price_mean=Decimal("0.47"),
        volume=Decimal("10.00"),
        open_interest=Decimal("20.00"),
        raw_payload={"end_period_ts": int(end_at.timestamp())},
    )


class FakeResult:
    data: list[dict[str, Any]] = []


class FakeTable:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.payload: dict[str, Any] = {}
        self.conflicts: list[str] = []
        self.ignore_duplicates = False

    def upsert(
        self,
        payload: dict[str, Any] | list[dict[str, Any]],
        *,
        on_conflict: str,
        ignore_duplicates: bool = False,
    ) -> FakeTable:
        self.payload = payload
        self.conflicts = on_conflict.split(",")
        self.ignore_duplicates = ignore_duplicates
        return self

    def execute(self) -> FakeResult:
        payloads = (
            self.payload
            if isinstance(self.payload, list)
            else [self.payload]
        )
        for payload in payloads:
            key = tuple(payload.get(column) for column in self.conflicts)
            existing = next(
                (
                    row
                    for row in self.rows
                    if tuple(row.get(column) for column in self.conflicts) == key
                ),
                None,
            )
            if existing is None:
                self.rows.append(dict(payload))
            elif not self.ignore_duplicates:
                existing.update(payload)
        return FakeResult()


class FakeClient:
    def __init__(self) -> None:
        self.rows: dict[str, list[dict[str, Any]]] = {
            "market_match_mappings": [],
            "market_snapshots": [],
        }

    def table(self, name: str) -> FakeTable:
        return FakeTable(self.rows[name])
