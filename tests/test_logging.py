"""Smoke tests for shared logging configuration."""

import logging

from logging_config import configure_logging, get_logger


def test_configure_logging_emits_record(caplog) -> None:
    configure_logging()
    logger = get_logger("test.logging")

    with caplog.at_level(logging.INFO):
        logger.info("logging smoke test")

    assert "logging smoke test" in caplog.text
