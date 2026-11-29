"""Database connection for the warehouse."""

from __future__ import annotations

from sqlalchemy import Engine, create_engine

from moringa_pipeline.settings import Settings, get_settings


def get_engine(settings: Settings | None = None) -> Engine:
    settings = settings or get_settings()
    # pool_pre_ping drops dead connections, e.g. after Postgres restarts.
    return create_engine(settings.warehouse_url(), pool_pre_ping=True)
