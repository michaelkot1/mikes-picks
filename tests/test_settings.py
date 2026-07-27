"""Tests for typed settings and secret redaction."""

from __future__ import annotations

import logging
from pathlib import Path

import pytest

from logging_config import configure_logging, log_settings_loaded
from settings import Settings, load_settings

FAKE_SUPABASE_URL = "https://example.supabase.co"
FAKE_SUPABASE_SECRET = "supabase-secret-value-12345"
FAKE_KALSHI_API_KEY = "kalshi-api-key-value-67890"
FAKE_KALSHI_PRIVATE_KEY = "kalshi-private-key-value-abcde"
FAKE_SOCCER_API_KEY = "soccer-api-key-value-fghij"


def _write_env_file(path: Path, *, include_soccer_key: bool = True) -> None:
    lines = [
        f"supabase_url={FAKE_SUPABASE_URL}",
        f"supabase_secret_key={FAKE_SUPABASE_SECRET}",
        f"kalshi_api_key={FAKE_KALSHI_API_KEY}",
        f'kalshi_private_key="{FAKE_KALSHI_PRIVATE_KEY}"',
    ]
    if include_soccer_key:
        lines.append(f"soccer_api_key={FAKE_SOCCER_API_KEY}")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture
def env_file(tmp_path: Path) -> Path:
    path = tmp_path / "test.env"
    _write_env_file(path)
    return path


def test_load_settings_from_env_file(env_file: Path) -> None:
    settings = load_settings(_env_file=env_file)

    assert settings.supabase_url == FAKE_SUPABASE_URL
    assert settings.supabase_secret_key.get_secret_value() == FAKE_SUPABASE_SECRET
    assert settings.kalshi_api_key.get_secret_value() == FAKE_KALSHI_API_KEY
    assert settings.kalshi_private_key.get_secret_value() == FAKE_KALSHI_PRIVATE_KEY
    assert settings.soccer_api_key is not None
    assert settings.soccer_api_key.get_secret_value() == FAKE_SOCCER_API_KEY


def test_supabase_url_derived_from_project_id(tmp_path: Path) -> None:
    env_file = tmp_path / "project-id.env"
    env_file.write_text(
        "\n".join(
            [
                "supabase_project_id=exampleprojectref",
                f"supabase_secret_key={FAKE_SUPABASE_SECRET}",
                f"kalshi_api_key={FAKE_KALSHI_API_KEY}",
                f'kalshi_private_key="{FAKE_KALSHI_PRIVATE_KEY}"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    settings = load_settings(_env_file=env_file)

    assert settings.supabase_url == "https://exampleprojectref.supabase.co"


def test_explicit_supabase_url_wins_over_project_id(tmp_path: Path) -> None:
    env_file = tmp_path / "both-keys.env"
    env_file.write_text(
        "\n".join(
            [
                f"supabase_url={FAKE_SUPABASE_URL}",
                "supabase_project_id=otherprojectref",
                f"supabase_secret_key={FAKE_SUPABASE_SECRET}",
                f"kalshi_api_key={FAKE_KALSHI_API_KEY}",
                f'kalshi_private_key="{FAKE_KALSHI_PRIVATE_KEY}"',
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    settings = load_settings(_env_file=env_file)

    assert settings.supabase_url == FAKE_SUPABASE_URL


def test_soccer_api_key_optional(tmp_path: Path) -> None:
    env_file = tmp_path / "optional-soccer.env"
    _write_env_file(env_file, include_soccer_key=False)

    settings = load_settings(_env_file=env_file)

    assert settings.soccer_api_key is None


def test_settings_repr_and_str_redact_secrets(env_file: Path) -> None:
    settings = load_settings(_env_file=env_file)

    rendered = repr(settings)
    assert FAKE_SUPABASE_SECRET not in rendered
    assert FAKE_KALSHI_API_KEY not in rendered
    assert FAKE_KALSHI_PRIVATE_KEY not in rendered
    assert FAKE_SOCCER_API_KEY not in rendered
    assert "SecretStr('**********')" in rendered

    assert str(settings) == rendered


def test_settings_log_output_redacts_secrets(
    env_file: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    configure_logging()
    settings = load_settings(_env_file=env_file)
    logger = logging.getLogger("test.settings")

    with caplog.at_level(logging.INFO):
        log_settings_loaded(logger, settings)

    log_text = caplog.text
    assert FAKE_SUPABASE_URL in log_text
    assert FAKE_SUPABASE_SECRET not in log_text
    assert FAKE_KALSHI_API_KEY not in log_text
    assert FAKE_KALSHI_PRIVATE_KEY not in log_text
    assert FAKE_SOCCER_API_KEY not in log_text


def test_settings_not_instantiated_at_import() -> None:
    import settings as settings_module

    assert not hasattr(settings_module, "settings")
    assert callable(settings_module.load_settings)
    assert settings_module.Settings is Settings


def test_m7_risk_and_live_orders_defaults(env_file: Path) -> None:
    settings = load_settings(_env_file=env_file)

    assert settings.live_orders is False
    assert settings.tennis_live_orders is False
    assert settings.risk_max_contracts == 1
    assert settings.risk_max_notional_dollars == 10.0
    assert settings.risk_max_concurrent_positions == 1
    assert settings.risk_daily_loss_limit_dollars == 25.0
    assert settings.risk_kill_switch is False


def test_m7_risk_keys_load_from_env(tmp_path: Path) -> None:
    env_file = tmp_path / "m7.env"
    _write_env_file(env_file)
    with env_file.open("a", encoding="utf-8") as handle:
        handle.write(
            "\n".join(
                [
                    "live_orders=true",
                    "tennis_live_orders=true",
                    "risk_max_contracts=3",
                    "risk_max_notional_dollars=50.5",
                    "risk_max_concurrent_positions=2",
                    "risk_daily_loss_limit_dollars=100.0",
                    "risk_kill_switch=true",
                    "",
                ]
            )
        )

    settings = load_settings(_env_file=env_file)

    assert settings.live_orders is True
    assert settings.tennis_live_orders is True
    assert settings.risk_max_contracts == 3
    assert settings.risk_max_notional_dollars == 50.5
    assert settings.risk_max_concurrent_positions == 2
    assert settings.risk_daily_loss_limit_dollars == 100.0
    assert settings.risk_kill_switch is True
    rendered = repr(settings)
    assert FAKE_KALSHI_API_KEY not in rendered
    assert "live_orders=True" in rendered
    assert "tennis_live_orders=True" in rendered
