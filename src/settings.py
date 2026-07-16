"""Typed application settings loaded from environment variables."""

from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

_SECRET_FIELDS = (
    "supabase_secret_key",
    "kalshi_api_key",
    "kalshi_private_key",
    "soccer_api_key",
)


class Settings(BaseSettings):
    """Server-side credentials and service endpoints for ingestion and modeling."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    supabase_url: str
    supabase_secret_key: SecretStr
    kalshi_api_key: SecretStr
    kalshi_private_key: SecretStr
    soccer_api_key: SecretStr | None = None

    def __repr__(self) -> str:
        return (
            f"Settings(supabase_url={self.supabase_url!r}, "
            f"supabase_secret_key=SecretStr('**********'), "
            f"kalshi_api_key=SecretStr('**********'), "
            f"kalshi_private_key=SecretStr('**********'), "
            f"soccer_api_key={self._secret_repr(self.soccer_api_key)})"
        )

    def __str__(self) -> str:
        return self.__repr__()

    @staticmethod
    def _secret_repr(value: SecretStr | None) -> str:
        if value is None:
            return "None"
        return "SecretStr('**********')"


def load_settings(
    *,
    _env_file: str | Path | None = None,
) -> Settings:
    """Load settings from the environment.

    Pass ``_env_file`` in tests to load from a temporary env file instead of
    the default ``.env``. Settings are not created at import time.
    """
    if _env_file is not None:
        return Settings(_env_file=_env_file)
    return Settings()
