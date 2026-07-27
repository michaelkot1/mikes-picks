"""In-memory fake of supabase-py for tennis_* tables."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any


@dataclass
class FakeResult:
    data: list[dict[str, Any]]


@dataclass
class FakeTable:
    name: str
    rows: list[dict[str, Any]]
    _filters: list[tuple[str, Any]] = field(default_factory=list)
    _op: str | None = None
    _payload: dict[str, Any] | None = None
    _on_conflict: list[str] = field(default_factory=list)
    _order_by: list[tuple[str, bool]] = field(default_factory=list)
    _range: tuple[int, int] | None = None

    def select(self, *_cols: str) -> FakeTable:
        self._op = "select"
        return self

    def eq(self, column: str, value: Any) -> FakeTable:
        self._filters.append((column, value))
        return self

    def order(self, column: str, *, desc: bool = False) -> FakeTable:
        self._order_by.append((column, desc))
        return self

    def range(self, start: int, stop: int) -> FakeTable:
        # Mirrors PostgREST: inclusive zero-based row offsets.
        self._range = (start, stop)
        return self

    def insert(self, payload: dict[str, Any]) -> FakeTable:
        self._op = "insert"
        self._payload = payload
        return self

    def upsert(
        self,
        payload: dict[str, Any],
        *,
        on_conflict: str = "",
        ignore_duplicates: bool = False,
    ) -> FakeTable:
        self._op = "upsert"
        self._payload = payload
        self._on_conflict = [c.strip() for c in on_conflict.split(",") if c.strip()]
        return self

    def execute(self) -> FakeResult:
        if self._op == "select":
            data = [
                row
                for row in self.rows
                if all(row.get(col) == val for col, val in self._filters)
            ]
            for column, desc in reversed(self._order_by):
                data = sorted(data, key=lambda row: row.get(column), reverse=desc)
            if self._range is not None:
                start, stop = self._range
                data = data[start : stop + 1]
            return FakeResult(data=[dict(row) for row in data])
        if self._op == "insert":
            row = dict(self._payload or {})
            row.setdefault("id", str(uuid.uuid4()))
            self.rows.append(row)
            return FakeResult(data=[dict(row)])
        if self._op == "upsert":
            payload = dict(self._payload or {})
            if self._on_conflict:
                key = tuple(payload.get(c) for c in self._on_conflict)
                for row in self.rows:
                    if tuple(row.get(c) for c in self._on_conflict) == key:
                        row.update(payload)
                        return FakeResult(data=[dict(row)])
            payload.setdefault("id", str(uuid.uuid4()))
            self.rows.append(payload)
            return FakeResult(data=[dict(payload)])
        raise AssertionError(f"execute() called without an operation on {self.name}")


class FakeTennisSupabaseClient:
    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {
            "tennis_players": [],
            "tennis_player_aliases": [],
            "tennis_matches": [],
            "tennis_rankings": [],
        }

    def table(self, name: str) -> FakeTable:
        return FakeTable(name=name, rows=self.tables[name])
