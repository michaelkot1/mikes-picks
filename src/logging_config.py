"""Shared stdlib logging configuration for all modules."""

from __future__ import annotations

import logging
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from settings import Settings

DEFAULT_LOG_FORMAT = "%(asctime)s %(levelname)s %(name)s: %(message)s"


def configure_logging(level: int = logging.INFO) -> None:
    """Configure root logging once for the application."""
    root = logging.getLogger()
    if root.handlers:
        root.setLevel(level)
        return

    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(logging.Formatter(DEFAULT_LOG_FORMAT))
    root.addHandler(handler)
    root.setLevel(level)


def get_logger(name: str) -> logging.Logger:
    """Return a module logger using the shared configuration."""
    return logging.getLogger(name)


def log_settings_loaded(logger: logging.Logger, settings: Settings) -> None:
    """Emit a startup log line without exposing secret values."""
    logger.info("Settings loaded for supabase_url=%s", settings.supabase_url)
