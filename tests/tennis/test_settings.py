"""Tennis settings load + secret redaction (T0-2 / T0-7)."""

from __future__ import annotations

from pathlib import Path

from settings import load_settings

FAKE_SUPABASE_URL = "https://example.supabase.co"
FAKE_SUPABASE_SECRET = "supabase-secret-value-12345"
FAKE_KALSHI_API_KEY = "kalshi-api-key-value-67890"
FAKE_KALSHI_PRIVATE_KEY = "kalshi-private-key-value-abcde"
FAKE_LIVETENNIS_API_KEY = "livetennis-api-key-value-xyz99"
FAKE_MATCHSTAT_KEY = "matchstat-rapidapi-key-value-abc"


def _write_env_file(path: Path, *, include_tennis_key: bool = True) -> None:
    lines = [
        f"supabase_url={FAKE_SUPABASE_URL}",
        f"supabase_secret_key={FAKE_SUPABASE_SECRET}",
        f"kalshi_api_key={FAKE_KALSHI_API_KEY}",
        f'kalshi_private_key="{FAKE_KALSHI_PRIVATE_KEY}"',
    ]
    if include_tennis_key:
        lines.append(f"LIVETENNIS_API_KEY={FAKE_LIVETENNIS_API_KEY}")
        lines.append(f"matchstat_rapidapi_key={FAKE_MATCHSTAT_KEY}")
        lines.append("matchstat_rapidapi_host=matchstat.example.rapidapi.com")
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def test_livetennis_api_key_loads_from_temp_env(tmp_path: Path) -> None:
    env_file = tmp_path / "tennis.env"
    _write_env_file(env_file, include_tennis_key=True)

    settings = load_settings(_env_file=env_file)

    assert settings.livetennis_api_key is not None
    assert settings.livetennis_api_key.get_secret_value() == FAKE_LIVETENNIS_API_KEY
    assert settings.matchstat_rapidapi_key is not None
    assert settings.matchstat_rapidapi_key.get_secret_value() == FAKE_MATCHSTAT_KEY
    assert settings.matchstat_rapidapi_host == "matchstat.example.rapidapi.com"


def test_livetennis_api_key_optional(tmp_path: Path) -> None:
    env_file = tmp_path / "no-tennis.env"
    _write_env_file(env_file, include_tennis_key=False)

    settings = load_settings(_env_file=env_file)

    assert settings.livetennis_api_key is None
    assert settings.matchstat_rapidapi_key is None


def test_tennis_secrets_absent_from_repr_and_str(tmp_path: Path) -> None:
    env_file = tmp_path / "redact.env"
    _write_env_file(env_file, include_tennis_key=True)

    settings = load_settings(_env_file=env_file)
    rendered = repr(settings)

    assert FAKE_LIVETENNIS_API_KEY not in rendered
    assert FAKE_MATCHSTAT_KEY not in rendered
    assert FAKE_SUPABASE_SECRET not in rendered
    assert FAKE_KALSHI_API_KEY not in rendered
    assert "SecretStr('**********')" in rendered
    assert str(settings) == rendered
