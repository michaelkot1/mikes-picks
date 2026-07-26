"""M6.5 settled map + bulk candle archive unit tests."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

from markets.archive import (
    archive_mapped_candlesticks,
    clamp_end_before_kickoff,
    filter_pre_kickoff,
    select_mapped_game_1x2,
)
from markets.cli import summarize_map_settled
from markets.discovery import DiscoveredMarket
from markets.mapping import MatchRow
from markets.models import MarketMatchMapping, MarketSnapshot
from markets.repository import MarketRepository

UTC = timezone.utc
KICKOFF = datetime(2025, 3, 8, 20, tzinfo=UTC)


def _market(
    ticker: str,
    *,
    series: str = "KXMLSGAME",
    contract_type: str = "team_win",
    status: str = "settled",
) -> DiscoveredMarket:
    return DiscoveredMarket(
        market_ticker=ticker,
        series_ticker=series,
        event_ticker=ticker.rsplit("-", 1)[0],
        title="Test",
        yes_sub_title="",
        status=status,
        contract_type=contract_type,
    )


def _mapping(
    ticker: str,
    *,
    status: str = "unmapped",
    series: str = "KXMLSGAME",
    contract_type: str = "team_win",
    contract_outcome: str | None = None,
    match_id: str | None = None,
) -> MarketMatchMapping:
    return MarketMatchMapping(
        market_ticker=ticker,
        series_ticker=series,
        mapping_status=status,  # type: ignore[arg-type]
        match_id=match_id,
        contract_type=contract_type,
        contract_outcome=contract_outcome,  # type: ignore[arg-type]
    )


def test_summarize_map_settled_lists_unmapped() -> None:
    markets = [
        _market("KXMLSGAME-25MAR08SEAPOR-SEA"),
        _market("KXMLSGAME-25MAR08SEAPOR-TIE", contract_type="draw"),
        _market("KXMLSGAME-25MAR08SEAPOR-POR"),
    ]
    mappings = [
        _mapping(
            "KXMLSGAME-25MAR08SEAPOR-SEA",
            status="mapped",
            match_id="m1",
            contract_outcome="home",
        ),
        _mapping("KXMLSGAME-25MAR08SEAPOR-TIE", contract_type="draw"),
        _mapping("KXMLSGAME-25MAR08SEAPOR-POR"),
    ]
    report = summarize_map_settled(
        markets,
        mappings,
        game_series_inventory={"settled": 3, "open": 0, "unopened": 0},
    )
    assert report["mapped_1x2"] == 1
    assert report["unmapped_tickers"] == [
        "KXMLSGAME-25MAR08SEAPOR-TIE",
        "KXMLSGAME-25MAR08SEAPOR-POR",
    ]
    assert "KXMLSGAME-25MAR08SEAPOR-TIE" in report["unmapped_tickers"]
    assert report["blocker"] is None


def test_summarize_map_settled_blocker_when_none_mapped() -> None:
    markets = [_market("KXMLSGAME-25MAR08SEAPOR-SEA")]
    mappings = [_mapping("KXMLSGAME-25MAR08SEAPOR-SEA")]
    report = summarize_map_settled(
        markets,
        mappings,
        game_series_inventory={"settled": 10, "open": 0, "unopened": 0},
    )
    assert report["mapped_1x2"] == 0
    assert report["unmapped_tickers"] == ["KXMLSGAME-25MAR08SEAPOR-SEA"]
    assert report["blocker"] is not None
    assert report["blocker"].startswith("kxmlsgame_settled_present_but_unmapped:")


def test_select_mapped_game_1x2_excludes_other_series() -> None:
    mappings = [
        _mapping(
            "KXMLSGAME-25MAR08SEAPOR-SEA",
            status="mapped",
            match_id="m1",
            contract_outcome="home",
        ),
        _mapping(
            "KXMLSBTTS-25MAR08SEAPOR-YES",
            status="mapped",
            series="KXMLSBTTS",
            match_id="m1",
            contract_outcome="home",
        ),
    ]
    selected = select_mapped_game_1x2(mappings)
    assert [m.market_ticker for m in selected] == [
        "KXMLSGAME-25MAR08SEAPOR-SEA"
    ]


def test_filter_pre_kickoff_rejects_post_kickoff() -> None:
    snaps = [
        _snapshot(KICKOFF - timedelta(hours=2)),
        _snapshot(KICKOFF - timedelta(seconds=1)),
        _snapshot(KICKOFF),
        _snapshot(KICKOFF + timedelta(hours=1)),
    ]
    kept, rejected = filter_pre_kickoff(snaps, kickoff_at=KICKOFF)
    assert len(kept) == 2
    assert rejected == 2
    assert all(s.period_end_at < KICKOFF for s in kept)


def test_archive_clamps_end_and_skips_post_kickoff_on_append() -> None:
    mapping = _mapping(
        "KXMLSGAME-25MAR08SEAPOR-SEA",
        status="mapped",
        match_id="match-1",
        contract_outcome="home",
    )
    match = MatchRow(
        id="match-1",
        kickoff_at=KICKOFF,
        home_team_id="sea",
        away_team_id="por",
        status="FT",
    )
    client = FakeHistoricalClient(
        {
            mapping.market_ticker: [
                _snapshot(KICKOFF - timedelta(hours=1), match_id="match-1"),
                _snapshot(KICKOFF + timedelta(minutes=30), match_id="match-1"),
            ]
        }
    )
    repository = MarketRepository(FakeSupabase())
    summary = archive_mapped_candlesticks(
        client=client,
        repository=repository,
        mappings=[mapping],
        matches_by_id={match.id: match},
        interval_minutes=60,
        lookback_hours=48,
    )
    assert summary["snapshots_fetched"] == 2
    assert summary["snapshots_rejected_post_kickoff"] == 1
    assert summary["snapshots_appended"] == 1
    assert len(repository.load_snapshots_for_ticker(mapping.market_ticker)) == 1
    # fetch window end is strictly before kickoff
    assert client.last_end_at == clamp_end_before_kickoff(KICKOFF)
    assert client.last_end_at < KICKOFF


def test_archive_double_run_idempotent() -> None:
    mapping = _mapping(
        "KXMLSGAME-25MAR08SEAPOR-SEA",
        status="mapped",
        match_id="match-1",
        contract_outcome="home",
    )
    match = MatchRow(
        id="match-1",
        kickoff_at=KICKOFF,
        home_team_id="sea",
        away_team_id="por",
        status="FT",
    )
    snaps = [_snapshot(KICKOFF - timedelta(hours=1), match_id="match-1")]
    client = FakeHistoricalClient({mapping.market_ticker: snaps})
    store = FakeSupabase()
    repository = MarketRepository(store)
    kwargs = dict(
        client=client,
        repository=repository,
        mappings=[mapping],
        matches_by_id={match.id: match},
        interval_minutes=60,
        lookback_hours=24,
    )
    first = archive_mapped_candlesticks(**kwargs)
    second = archive_mapped_candlesticks(**kwargs)
    assert first["snapshots_appended"] == 1
    assert second["snapshots_appended"] == 1  # attempted append count
    assert len(store.rows["market_snapshots"]) == 1


def test_archive_multi_ticker() -> None:
    mappings = [
        _mapping(
            "KXMLSGAME-25MAR08SEAPOR-SEA",
            status="mapped",
            match_id="match-1",
            contract_outcome="home",
        ),
        _mapping(
            "KXMLSGAME-25MAR08SEAPOR-TIE",
            status="mapped",
            match_id="match-1",
            contract_type="draw",
            contract_outcome="draw",
        ),
    ]
    match = MatchRow(
        id="match-1",
        kickoff_at=KICKOFF,
        home_team_id="sea",
        away_team_id="por",
        status="FT",
    )
    client = FakeHistoricalClient(
        {
            m.market_ticker: [
                _snapshot(
                    KICKOFF - timedelta(hours=1),
                    match_id="match-1",
                    ticker=m.market_ticker,
                )
            ]
            for m in mappings
        }
    )
    repository = MarketRepository(FakeSupabase())
    summary = archive_mapped_candlesticks(
        client=client,
        repository=repository,
        mappings=mappings,
        matches_by_id={match.id: match},
    )
    assert summary["tickers_selected"] == 2
    assert summary["snapshots_appended"] == 2


def _snapshot(
    end_at: datetime,
    *,
    match_id: str | None = None,
    ticker: str = "KXMLSGAME-25MAR08SEAPOR-SEA",
) -> MarketSnapshot:
    return MarketSnapshot(
        market_ticker=ticker,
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


class FakeHistoricalClient:
    def __init__(self, by_ticker: dict[str, list[MarketSnapshot]]) -> None:
        self.by_ticker = by_ticker
        self.last_end_at: datetime | None = None
        self.last_start_at: datetime | None = None

    def fetch_candlesticks(
        self,
        *,
        ticker: str,
        start_at: datetime,
        end_at: datetime,
        interval_minutes: int = 60,
        match_id: str | None = None,
    ) -> list[MarketSnapshot]:
        self.last_start_at = start_at
        self.last_end_at = end_at
        return list(self.by_ticker.get(ticker, []))


class FakeResult:
    data: list[dict[str, Any]] = []


class FakeTable:
    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows
        self.payload: dict[str, Any] = {}
        self.conflicts: list[str] = []
        self.ignore_duplicates = False
        self._eq: dict[str, Any] = {}
        self._order: tuple[str, bool] | None = None
        self._range: tuple[int, int] | None = None
        self._select = "*"

    def select(self, columns: str = "*") -> FakeTable:
        self._select = columns
        return self

    def eq(self, column: str, value: Any) -> FakeTable:
        self._eq[column] = value
        return self

    def order(self, column: str, *, desc: bool = False) -> FakeTable:
        self._order = (column, desc)
        return self

    def range(self, start: int, end: int) -> FakeTable:
        self._range = (start, end)
        return self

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
        if self.payload:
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
                        if tuple(row.get(column) for column in self.conflicts)
                        == key
                    ),
                    None,
                )
                if existing is None:
                    self.rows.append(dict(payload))
                elif not self.ignore_duplicates:
                    existing.update(payload)
            result = FakeResult()
            result.data = []
            return result

        rows = list(self.rows)
        for column, value in self._eq.items():
            rows = [row for row in rows if row.get(column) == value]
        if self._order is not None:
            column, desc = self._order
            rows.sort(key=lambda row: row.get(column) or "", reverse=desc)
        if self._range is not None:
            start, end = self._range
            rows = rows[start : end + 1]
        result = FakeResult()
        result.data = rows
        return result


class FakeSupabase:
    def __init__(self) -> None:
        self.rows: dict[str, list[dict[str, Any]]] = {
            "market_match_mappings": [],
            "market_snapshots": [],
        }

    def table(self, name: str) -> FakeTable:
        return FakeTable(self.rows[name])
