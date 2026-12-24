"""Settings come from .env, product rules come from config/*.yaml."""
from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Any, Literal

import yaml
from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

ROOT = Path(__file__).resolve().parents[2]
LOCAL_HOSTS = {"127.0.0.1", "localhost", "::1"}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=ROOT / ".env", extra="ignore")

    app_mode: Literal["demo", "live"] = "demo"
    app_timezone: str = "America/Detroit"
    app_data_dir: Path = Path("./data")
    app_bind_host: str = "127.0.0.1"
    app_port: int = 8000
    app_allowed_hosts: str = "localhost,127.0.0.1"
    app_access_token: SecretStr = SecretStr("")

    free_only: bool = True
    allow_paid_apis: bool = False
    llm_api_enabled: bool = False

    odds_api_key: SecretStr = SecretStr("")
    balldontlie_api_key: SecretStr = SecretStr("")
    nba_stats_enabled: bool = True
    nba_injury_report_enabled: bool = True
    odds_api_enabled: bool = True
    balldontlie_enabled: bool = True
    manual_quotes_enabled: bool = True

    odds_monthly_credit_cap: int = 500
    odds_reserved_credits: int = 25
    odds_preferred_book: str = "espnbet"
    odds_preferred_region: str = "us2"

    @model_validator(mode="after")
    def _guard(self) -> Settings:
        if not self.free_only or self.allow_paid_apis or self.llm_api_enabled:
            raise ValueError(
                "This version is free-only. Set FREE_ONLY=true, ALLOW_PAID_APIS=false "
                "and LLM_API_ENABLED=false."
            )
        if self.odds_monthly_credit_cap > 500:
            raise ValueError("ODDS_MONTHLY_CREDIT_CAP cannot exceed the free tier (500).")
        if self.app_bind_host not in LOCAL_HOSTS and len(self.app_access_token.get_secret_value()) < 16:
            raise ValueError(
                "APP_ACCESS_TOKEN (16+ characters) is required before binding to a non-local address."
            )
        return self

    @property
    def data_dir(self) -> Path:
        base = self.app_data_dir if self.app_data_dir.is_absolute() else ROOT / self.app_data_dir
        # Demo and live never share a directory, so neither can stand in for the other.
        path = base / self.app_mode
        path.mkdir(parents=True, exist_ok=True)
        return path

    @property
    def db_path(self) -> Path:
        return self.data_dir / "app.sqlite"

    @property
    def is_demo(self) -> bool:
        return self.app_mode == "demo"

    @property
    def allowed_hosts(self) -> list[str]:
        return [h.strip() for h in self.app_allowed_hosts.split(",") if h.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


@lru_cache
def load_yaml(name: str) -> dict[str, Any]:
    return yaml.safe_load((ROOT / "config" / f"{name}.yaml").read_text(encoding="utf-8"))
