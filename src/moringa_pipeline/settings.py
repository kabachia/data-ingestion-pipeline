"""Configuration, kept outside the code.

Two sources, split by what changes where:

* Environment variables (or a local ``.env`` file) hold anything that differs between
  machines or is secret: database connection, data folder, log settings.
* ``conf/pipeline.yaml`` holds what the pipeline processes and the business settings:
  which source files exist, their keys, the exercise's "today" date.
"""

from __future__ import annotations

from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml
from pydantic import BaseModel, SecretStr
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

    log_level: str = "INFO"
    log_format: str = "json"  # "json" for machines, "console" for people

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


class SourceConfig(BaseModel):
    """One input file and the column(s) that identify a row in it."""

    file: str
    key: list[str]


class PipelineConfig(BaseModel):
    """Contents of ``conf/pipeline.yaml``."""

    as_of_date: date
    sources: dict[str, SourceConfig]
    reference: dict[str, SourceConfig]


@lru_cache
def get_settings() -> Settings:
    return Settings()


def load_pipeline_config(path: Path | None = None) -> PipelineConfig:
    path = path or get_settings().pipeline_config
    with open(path, encoding="utf-8") as fh:
        return PipelineConfig.model_validate(yaml.safe_load(fh))
