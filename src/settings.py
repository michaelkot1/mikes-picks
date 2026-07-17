"""Typed application settings loaded from environment variables."""

from pathlib import Path

from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Server-side credentials and service endpoints for ingestion and modeling."""

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # M0-3 contract prefers supabase_url; supabase_project_id is accepted as a
    # fallback (the hosted URL is always https://<project_id>.supabase.co).
    supabase_url: str
    supabase_project_id: str | None = None
    supabase_secret_key: SecretStr
    kalshi_api_key: SecretStr
    kalshi_private_key: SecretStr
    soccer_api_key: SecretStr | None = None

    @model_validator(mode="before")
    @classmethod
    def _derive_supabase_url(cls, data: object) -> object:
        if isinstance(data, dict) and not data.get("supabase_url"):
            project_id = data.get("supabase_project_id")
            if project_id:
                data["supabase_url"] = f"https://{project_id}.supabase.co"
        return data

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
