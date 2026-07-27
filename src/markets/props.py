"""BTTS / main-totals helpers for KXMLSBTTS and KXMLSTOTAL (M7-R2).

Schema decision (recorded in SPEC.md §3): do **not** expand DB
``contract_outcome`` beyond home/draw/away without owner approval. Prop
markets map to a match with ``contract_outcome=NULL``; line/side live in
``mapping_note`` (``prop:btts_yes`` / ``prop:over:2.5``) and are parsed
in-process for board/paper edge.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Iterable

from markets.discovery import DiscoveredMarket
from markets.models import MarketMatchMapping

BTTS_SERIES = "KXMLSBTTS"
TOTAL_SERIES = "KXMLSTOTAL"
# Kalshi main soccer total: suffix N means "over (N − 0.5)"; N=3 → 2.5.
MAIN_TOTAL_LINE = 2.5
_PROP_NOTE = re.compile(
    r"^prop:(?P<kind>btts_yes|over):?(?P<line>\d+(?:\.\d+)?)?$"
)
_OVER_LINE = re.compile(
    r"over\s+(\d+(?:\.\d+)?)",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class PropContract:
    """In-memory prop identity for edge/board (not a DB contract_outcome)."""

    kind: str  # "btts_yes" | "over"
    line: float | None = None

    @property
    def label(self) -> str:
        if self.kind == "btts_yes":
            return "btts"
        if self.kind == "over" and self.line is not None:
            return f"over_{self.line:g}"
        return self.kind

    def to_mapping_note(self) -> str:
        if self.kind == "btts_yes":
            return "prop:btts_yes"
        return f"prop:over:{self.line:g}"


def parse_total_line(market: DiscoveredMarket) -> float | None:
    """Parse over-line from title/subtitle or ticker suffix.

    Observed Kalshi pattern (2026-07): ticker ``…-3`` + title
    ``Will over 2.5 goals be scored?`` → line 2.5.
    """
    for text in (market.yes_sub_title, market.title):
        if not text:
            continue
        found = _OVER_LINE.search(text)
        if found:
            return float(found.group(1))
    suffix = (
        market.market_ticker.rsplit("-", 1)[-1]
        if "-" in market.market_ticker
        else ""
    )
    if suffix.isdigit():
        # Suffix N ↔ over (N − 0.5)
        return int(suffix) - 0.5
    return None


def prop_contract_for_market(market: DiscoveredMarket) -> PropContract | None:
    if market.series_ticker == BTTS_SERIES or market.contract_type == "btts":
        return PropContract(kind="btts_yes")
    if market.series_ticker == TOTAL_SERIES or market.contract_type == "total":
        line = parse_total_line(market)
        if line is None:
            return None
        return PropContract(kind="over", line=line)
    return None


def annotate_prop_mapping(
    mapping: MarketMatchMapping,
    market: DiscoveredMarket,
) -> MarketMatchMapping:
    """Attach prop note when match-mapped BTTS/total; leave 1X2 unchanged."""
    if mapping.mapping_status != "mapped" or mapping.match_id is None:
        return mapping
    prop = prop_contract_for_market(market)
    if prop is None:
        return mapping
    note = prop.to_mapping_note()
    if mapping.mapping_note and mapping.mapping_note != note:
        note = f"{note}; {mapping.mapping_note}"
    return MarketMatchMapping(
        market_ticker=mapping.market_ticker,
        mapping_status=mapping.mapping_status,
        series_ticker=mapping.series_ticker or market.series_ticker,
        match_id=mapping.match_id,
        contract_type=mapping.contract_type or market.contract_type,
        contract_outcome=mapping.contract_outcome,
        candidate_match_ids=mapping.candidate_match_ids,
        mapping_note=note,
    )


def parse_prop_note(note: str | None) -> PropContract | None:
    if not note:
        return None
    head = note.split(";", 1)[0].strip()
    found = _PROP_NOTE.match(head)
    if not found:
        return None
    kind = found.group("kind")
    if kind == "btts_yes":
        return PropContract(kind="btts_yes")
    line_raw = found.group("line")
    if line_raw is None:
        return None
    return PropContract(kind="over", line=float(line_raw))


def prop_from_mapping(mapping: MarketMatchMapping) -> PropContract | None:
    parsed = parse_prop_note(mapping.mapping_note)
    if parsed is not None:
        return parsed
    # Fallback for mapped rows persisted before notes existed.
    if mapping.contract_type == "btts" or mapping.series_ticker == BTTS_SERIES:
        return PropContract(kind="btts_yes")
    if mapping.contract_type == "total" or mapping.series_ticker == TOTAL_SERIES:
        # Reconstruct a synthetic market for line parse from ticker alone.
        synthetic = DiscoveredMarket(
            market_ticker=mapping.market_ticker,
            series_ticker=mapping.series_ticker or TOTAL_SERIES,
            event_ticker=mapping.market_ticker.rsplit("-", 1)[0],
            title="",
            yes_sub_title="",
            status="",
            contract_type="total",
        )
        line = parse_total_line(synthetic)
        if line is None:
            return None
        return PropContract(kind="over", line=line)
    return None


def is_main_total(prop: PropContract, *, main_line: float = MAIN_TOTAL_LINE) -> bool:
    return prop.kind == "over" and prop.line is not None and abs(prop.line - main_line) < 1e-9


def select_prop_mappings_for_board(
    mappings: Iterable[MarketMatchMapping],
    *,
    main_line: float = MAIN_TOTAL_LINE,
) -> list[MarketMatchMapping]:
    """Keep mapped BTTS + main-total (2.5) contracts for board/paper props."""
    selected: list[MarketMatchMapping] = []
    for mapping in mappings:
        if mapping.mapping_status != "mapped" or mapping.match_id is None:
            continue
        prop = prop_from_mapping(mapping)
        if prop is None:
            continue
        if prop.kind == "btts_yes" or is_main_total(prop, main_line=main_line):
            selected.append(mapping)
    return selected


def summarize_prop_mapping_coverage(
    mappings: Iterable[MarketMatchMapping],
    *,
    main_line: float = MAIN_TOTAL_LINE,
) -> dict[str, object]:
    mapped_btts = 0
    mapped_main_total = 0
    mapped_other_total = 0
    unmapped_btts: list[str] = []
    unmapped_total: list[str] = []
    for mapping in mappings:
        series = mapping.series_ticker or ""
        is_btts = series == BTTS_SERIES or mapping.contract_type == "btts"
        is_total = series == TOTAL_SERIES or mapping.contract_type == "total"
        if not (is_btts or is_total):
            continue
        if mapping.mapping_status != "mapped" or mapping.match_id is None:
            if is_btts:
                unmapped_btts.append(mapping.market_ticker)
            else:
                unmapped_total.append(mapping.market_ticker)
            continue
        prop = prop_from_mapping(mapping)
        if prop is None:
            if is_btts:
                unmapped_btts.append(mapping.market_ticker)
            else:
                unmapped_total.append(mapping.market_ticker)
            continue
        if prop.kind == "btts_yes":
            mapped_btts += 1
        elif is_main_total(prop, main_line=main_line):
            mapped_main_total += 1
        else:
            mapped_other_total += 1
    return {
        "mapped_btts": mapped_btts,
        "mapped_main_total": mapped_main_total,
        "mapped_other_total": mapped_other_total,
        "main_total_line": main_line,
        "unmapped_btts_tickers": sorted(unmapped_btts),
        "unmapped_total_tickers": sorted(unmapped_total),
        "board_ready": mapped_btts >= 1 and mapped_main_total >= 1,
    }
