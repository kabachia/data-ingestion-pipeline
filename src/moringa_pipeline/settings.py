"""Configuration, kept outside the code.

Two sources, split by what changes where:

* Environment variables (or a local ``.env`` file) hold anything that differs between
  machines or is secret: database connection, data folder, log settings.
* ``conf/pipeline.yaml`` holds what the pipeline processes and the business settings:
  which source files exist, their keys, the exercise's "today" date.
"""

from __future__ import annotations

import re
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, SecretStr, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy.engine import URL


class Settings(BaseSettings):
    """Runtime settings, read from environment variables (case-insensitive) or ``.env``."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    warehouse_host: str = "localhost"
    warehouse_port: int = 5432
    warehouse_db: str = "warehouse"
    warehouse_user: str = "warehouse"
    warehouse_password: SecretStr = SecretStr("warehouse")

    data_dir: Path = Path("candidate_data")
    pipeline_config: Path = Path("conf/pipeline.yaml")

    # Overrides as_of_date from pipeline.yaml, e.g. one month at a time during a backfill.
    as_of_date: date | None = None

    log_level: str = "INFO"
    log_format: str = "json"  # "json" for machines, "console" for people

    # Alerts: a Slack incoming webhook. Unset means alerts are only logged (a stub).
    slack_webhook_url: SecretStr | None = None
    alert_environment: str = "local"  # shown in alerts, e.g. dev, staging, production

    @field_validator("slack_webhook_url", mode="before")
    @classmethod
    def _blank_is_unset(cls, value: object) -> object:
        # .env.example ships SLACK_WEBHOOK_URL= (empty); that means "no webhook".
        return None if isinstance(value, str) and not value.strip() else value

    def warehouse_url(self) -> URL:
        """SQLAlchemy URL for the warehouse. ``URL.create`` escapes special characters."""
        return URL.create(
            drivername="postgresql+psycopg",
            username=self.warehouse_user,
            password=self.warehouse_password.get_secret_value(),
            host=self.warehouse_host,
            port=self.warehouse_port,
            database=self.warehouse_db,
        )


_IDENTIFIER = re.compile(r"^[a-z_][a-z0-9_]*$")


def _check_identifier(name: str) -> str:
    # Names from the config end up in SQL (table and column names), so only plain
    # lower-case identifiers are allowed.
    if not _IDENTIFIER.match(name):
        raise ValueError(f"not a plain lower-case identifier: {name!r}")
    return name


class SourceConfig(BaseModel):
    """One kind of input file: where to find it, its key and its expected header."""

    pattern: str  # file name or glob, relative to DATA_DIR
    key: list[str]
    columns: list[str]

    @field_validator("columns")
    @classmethod
    def _columns_are_identifiers(cls, columns: list[str]) -> list[str]:
        if len(set(columns)) != len(columns):
            raise ValueError(f"duplicate column names: {columns}")
        return [_check_identifier(c) for c in columns]

    @model_validator(mode="after")
    def _key_is_in_columns(self) -> SourceConfig:
        missing = set(self.key) - set(self.columns)
        if missing:
            raise ValueError(f"key columns not in columns: {sorted(missing)}")
        return self


class PipelineConfig(BaseModel):
    """Contents of ``conf/pipeline.yaml``."""

    as_of_date: date
    sources: dict[str, SourceConfig]
    reference: dict[str, SourceConfig]
    # Relative paths are resolved against the folder holding pipeline.yaml.
    mappings_file: Path = Path("mappings.yaml")
    fx_rates_file: Path = Path("fx_rates.csv")
    dq_checks_file: Path = Path("dq_checks.yaml")

    @field_validator("sources", "reference")
    @classmethod
    def _names_are_identifiers(cls, value: dict[str, SourceConfig]) -> dict[str, SourceConfig]:
        for name in value:
            _check_identifier(name)
        return value

    def all_sources(self) -> dict[str, SourceConfig]:
        """Reference tables first (other sources are checked against them), then extracts."""
        return {**self.reference, **self.sources}


@lru_cache
def get_settings() -> Settings:
    return Settings()


def load_pipeline_config(path: Path | None = None) -> PipelineConfig:
    path = path or get_settings().pipeline_config
    with open(path, encoding="utf-8") as fh:
        config = PipelineConfig.model_validate(yaml.safe_load(fh))
    base = Path(path).parent
    as_of_override = get_settings().as_of_date
    return config.model_copy(
        update={
            "as_of_date": as_of_override or config.as_of_date,
            "mappings_file": base / config.mappings_file,
            "fx_rates_file": base / config.fx_rates_file,
            "dq_checks_file": base / config.dq_checks_file,
        }
    )
