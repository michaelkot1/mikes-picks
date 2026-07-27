"""Smoke imports for tennis package stubs (T0-3 / T0-7)."""

from __future__ import annotations

import importlib

import pytest

PACKAGES = [
    "tennis",
    "tennis.ingestion",
    "tennis.features",
    "tennis.models",
    "tennis.markets",
    "tennis.signals",
    "tennis.backtest",
    "tennis.display",
]


@pytest.mark.parametrize("package_name", PACKAGES)
def test_tennis_package_imports(package_name: str) -> None:
    module = importlib.import_module(package_name)
    assert module.__doc__ is not None
