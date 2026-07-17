"""Shared fixtures for ingestion tests."""

from __future__ import annotations

import json
from collections.abc import Callable
from pathlib import Path

import pytest

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _load_fixture(name: str) -> dict:
    return json.loads((FIXTURES_DIR / name).read_text(encoding="utf-8"))


@pytest.fixture
def load_fixture() -> Callable[[str], dict]:
    return _load_fixture


@pytest.fixture
def fixtures_dir() -> Path:
    return FIXTURES_DIR
