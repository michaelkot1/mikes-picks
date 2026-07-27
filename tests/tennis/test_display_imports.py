"""T9-5 display package import / launch smoke (no Streamlit server)."""

from __future__ import annotations

import importlib

from tennis.display.refresh import DEFAULT_REFRESH_SECONDS, available_models
from tennis.models.registry import default_model_version


def test_display_package_imports() -> None:
    mod = importlib.import_module("tennis.display")
    assert mod is not None
    app = importlib.import_module("tennis.display.app")
    assert callable(getattr(app, "main", None))
    refresh = importlib.import_module("tennis.display.refresh")
    assert callable(refresh.refresh_board)


def test_display_models_from_registry() -> None:
    models = available_models()
    assert default_model_version() in models
    assert DEFAULT_REFRESH_SECONDS >= 15
    assert DEFAULT_REFRESH_SECONDS <= 30


def test_display_main_module_port() -> None:
    main_mod = importlib.import_module("tennis.display.__main__")
    assert main_mod.DEFAULT_PORT == 8010
