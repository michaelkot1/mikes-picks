"""Smoke tests for top-level package imports."""

import importlib

import pytest

PACKAGES = (
    "ingestion",
    "features",
    "models",
    "markets",
    "signals",
    "backtest",
)


@pytest.mark.parametrize("package_name", PACKAGES)
def test_package_imports(package_name: str) -> None:
    module = importlib.import_module(package_name)
    assert module.__doc__ is not None
