"""Typed application settings loaded from environment variables."""

from pathlib import Path

from pydantic import Field, SecretStr, model_validator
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
    kalshi_api_base_url: str = "https://external-api.kalshi.com/trade-api/v2"
    soccer_api_key: SecretStr | None = None

    # Tennis vertical (T-M0/T-M1) — LiveTennisAPI primary; Matchstat RapidAPI optional fallback.
    # Env: LIVETENNIS_API_KEY (pydantic-settings maps livetennis_api_key ↔ that name).
    livetennis_api_key: SecretStr | None = None
    # Deprecated: former API-Tennis key name. Ignored by LiveTennis primary path.
    tennis_api_key: SecretStr | None = None
    matchstat_rapidapi_key: SecretStr | None = None
    matchstat_rapidapi_host: str | None = None

    # M5 signal / paper defaults — conservative placeholders until SPEC.md
    # defines owner go/no-go thresholds, trade size, and meaningful window.
    signal_min_entry_edge: float = Field(
        default=0.03,
        description="Min conservative edge (model lower bound − break-even) to enter",
    )
    signal_uncertainty_margin: float = Field(
        default=0.02,
        description="Subtracted from model prob to form the conservative lower bound",
    )
    signal_exit_edge_floor: float = Field(
        default=0.0,
        description="Exit when conservative edge falls to/below this (edge evaporated)",
    )
    signal_profit_lock_dollars: float = Field(
        default=0.05,
        description="Exit when unrealized P&L per contract reaches this (YES bid − fees − entry)",
    )
    paper_contracts_per_trade: int = Field(
        default=1,
        description="Hypothetical contracts per paper entry (owner decision pending)",
    )
    paper_min_ask_depth: int = Field(
        default=1,
        description="Reject entry fills when order_book_summary ask depth is below this",
    )
    # M7-R1 entry timing (paper/research). None bounds = unrestricted.
    signal_entry_timing_mode: str = Field(
        default="first_signal",
        description="first_signal | always_late | window (see signals.timing)",
    )
    signal_entry_min_hours_to_kickoff: float | None = Field(
        default=None,
        description="Reject entries closer to kickoff than this many hours",
    )
    signal_entry_max_hours_to_kickoff: float | None = Field(
        default=None,
        description=(
            "Reject entries farther from kickoff than this many hours; "
            "None = unbounded (M7-R1 research proposes 24h in SPEC)"
        ),
    )
    signal_exit_force_hold: bool = Field(
        default=False,
        description="When true, ExitPolicy never exits early (M7-R4 hold baseline)",
    )

    # M7 bankroll / risk / execution — provisional safe defaults (SPEC.md §2).
    # Not owner-signed policy; full limit enforcement is M7-3.
    live_orders: bool = Field(
        default=False,
        description="When false (default), MLS execute CLI dry-runs only — never POST orders",
    )
    # T-M7 tennis enable — independent of MLS live_orders (TENNIS_PLAN.md §7).
    tennis_live_orders: bool = Field(
        default=False,
        description=(
            "When false (default), tennis execute dry-runs only — never POST. "
            "Independent of MLS live_orders; flip only after paper gates + owner sign-off"
        ),
    )
    risk_max_contracts: int = Field(
        default=1,
        description="PROVISIONAL max contracts per order (SPEC.md; owner TODO)",
    )
    risk_max_notional_dollars: float = Field(
        default=10.0,
        description="PROVISIONAL max notional dollars per order (SPEC.md; owner TODO)",
    )
    risk_max_concurrent_positions: int = Field(
        default=1,
        description="PROVISIONAL max concurrent open positions (SPEC.md; enforce in M7-3)",
    )
    risk_daily_loss_limit_dollars: float = Field(
        default=25.0,
        description="PROVISIONAL daily loss halt threshold (SPEC.md; enforce in M7-3)",
    )
    risk_kill_switch: bool = Field(
        default=False,
        description="When true, refuse live order path even if live_orders=true",
    )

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
            f"kalshi_api_base_url={self.kalshi_api_base_url!r}, "
            f"soccer_api_key={self._secret_repr(self.soccer_api_key)}, "
            f"livetennis_api_key={self._secret_repr(self.livetennis_api_key)}, "
            f"tennis_api_key={self._secret_repr(self.tennis_api_key)}, "
            f"matchstat_rapidapi_key={self._secret_repr(self.matchstat_rapidapi_key)}, "
            f"matchstat_rapidapi_host={self.matchstat_rapidapi_host!r}, "
            f"signal_min_entry_edge={self.signal_min_entry_edge!r}, "
            f"signal_uncertainty_margin={self.signal_uncertainty_margin!r}, "
            f"signal_exit_edge_floor={self.signal_exit_edge_floor!r}, "
            f"signal_profit_lock_dollars={self.signal_profit_lock_dollars!r}, "
            f"paper_contracts_per_trade={self.paper_contracts_per_trade!r}, "
            f"paper_min_ask_depth={self.paper_min_ask_depth!r}, "
            f"signal_entry_timing_mode={self.signal_entry_timing_mode!r}, "
            f"signal_entry_min_hours_to_kickoff="
            f"{self.signal_entry_min_hours_to_kickoff!r}, "
            f"signal_entry_max_hours_to_kickoff="
            f"{self.signal_entry_max_hours_to_kickoff!r}, "
            f"signal_exit_force_hold={self.signal_exit_force_hold!r}, "
            f"live_orders={self.live_orders!r}, "
            f"tennis_live_orders={self.tennis_live_orders!r}, "
            f"risk_max_contracts={self.risk_max_contracts!r}, "
            f"risk_max_notional_dollars={self.risk_max_notional_dollars!r}, "
            f"risk_max_concurrent_positions={self.risk_max_concurrent_positions!r}, "
            f"risk_daily_loss_limit_dollars={self.risk_daily_loss_limit_dollars!r}, "
            f"risk_kill_switch={self.risk_kill_switch!r})"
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
