"""In-memory fake of the supabase-py table API used by MatchRepository.

Emulates the unique constraints from the M1-2 migration so tests can assert
idempotency (re-runs create zero duplicates) without a live database.
"""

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

    def select(self, *_cols: str) -> FakeTable:
        self._op = "select"
        return self

    def eq(self, column: str, value: Any) -> FakeTable:
        self._filters.append((column, value))
        return self

    def insert(self, payload: dict[str, Any]) -> FakeTable:
        self._op = "insert"
        self._payload = payload
        return self

    def upsert(self, payload: dict[str, Any], *, on_conflict: str = "") -> FakeTable:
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


class FakeSupabaseClient:
    def __init__(self) -> None:
        self.tables: dict[str, list[dict[str, Any]]] = {
            "teams": [],
            "team_aliases": [],
            "matches": [],
        }

    def table(self, name: str) -> FakeTable:
        return FakeTable(name=name, rows=self.tables[name])
