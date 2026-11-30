"""Dashboard settings, from environment variables or .env (see .env.example)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class DashboardSettings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore", env_prefix="DASHBOARD_")

    # Signs the session cookie. Must be set to a long random value outside local development.
    secret_key: SecretStr = SecretStr("dev-only-change-me")
    # Accounts and roles; passwords come from the environment variables the file names.
    users_file: Path = Path("conf/dashboard_users.yaml")
    # "form": built-in login page. "header": trust a single-sign-on proxy in front of the app
    # (see auth.py). Only use "header" when the app is reachable through that proxy alone.
    auth_mode: Literal["form", "header"] = "form"
    # Seconds a query result is reused for the same filters. A new pipeline run invalidates
    # cached results anyway, because the cache key includes the latest run.
    cache_seconds: int = 600


@lru_cache
def get_dashboard_settings() -> DashboardSettings:
    return DashboardSettings()
