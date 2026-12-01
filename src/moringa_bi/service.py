"""Cached access to the data layer for the dashboard.

Results are cached per filter combination. The cache key also includes the latest
successful pipeline run, so a new load is visible at once instead of after the timeout.
The run status itself is cached for 30 seconds only.
"""

from __future__ import annotations

from flask import current_app
from flask_caching import Cache

from moringa_bi import data
from moringa_bi.data import Filters

cache = Cache()


def _engine():
    return current_app.extensions["moringa_engine"]


@cache.memoize(timeout=30)
def status() -> dict:
    return data.data_status(_engine())


def version() -> str:
    return str(status()["version"])


@cache.memoize()
def _options(version: str) -> dict:
    return data.filter_options(_engine())


def options() -> dict:
    return _options(version())


@cache.memoize()
def _funnel(version: str, filters: Filters):
    return data.funnel(_engine(), filters)


def funnel(filters: Filters):
    return _funnel(version(), filters)


@cache.memoize()
def _marketing(version: str, filters: Filters):
    return data.add_rolling(data.marketing(_engine(), filters))


def marketing(filters: Filters):
    return _marketing(version(), filters)


@cache.memoize()
def _revenue(version: str, filters: Filters):
    return (
        data.revenue_by_intake(_engine(), filters),
        data.collections_by_month(_engine(), filters),
        data.unallocated(_engine(), filters),
    )


def revenue(filters: Filters):
    return _revenue(version(), filters)


@cache.memoize()
def _journey(version: str, filters: Filters):
    return data.journey_times(_engine(), filters)


def journey(filters: Filters):
    return _journey(version(), filters)
