"""Login and role-based access.

Two ways in, chosen by DASHBOARD_AUTH_MODE:

* ``form`` (default): a login page checks the accounts in conf/dashboard_users.yaml. Each
  account's password comes from the environment variable the file names, so no password
  is ever in Git.
* ``header``: the hook for single sign-on. The app sits behind an authenticating proxy
  (e.g. oauth2-proxy in front of Google Workspace or Microsoft Entra ID), which signs the
  user in and passes ``X-Forwarded-User`` and ``X-Forwarded-Groups``. Groups map to roles
  through ``sso_groups``. The app must then be reachable only through the proxy, or anyone
  could send those headers.

Roles decide which views a user may open (``roles`` in the same file). The check runs on the
server for every page and every data callback, not only by hiding links: finance data is
never queried for a user without the finance view. The warehouse adds a second line of
defence with database roles (docs/governance.md).
"""

from __future__ import annotations

import hmac
import os
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

import yaml
from dotenv import dotenv_values
from flask import request
from flask_login import UserMixin, current_user

VIEWS = ("funnel", "marketing", "revenue")


@dataclass(frozen=True)
class AccessConfig:
    roles: dict[str, frozenset[str]]
    users: dict[str, dict]
    sso_groups: dict[str, str]


class User(UserMixin):
    def __init__(self, username: str, name: str, role: str, views: frozenset[str]):
        self.id = username
        self.name = name
        self.role = role
        self.views = views

    def can_view(self, view: str) -> bool:
        return view in self.views


@lru_cache
def load_access(path: Path) -> AccessConfig:
    with open(path, encoding="utf-8") as fh:
        raw = yaml.safe_load(fh)
    roles = {role: frozenset(views) for role, views in raw["roles"].items()}
    for role, views in roles.items():
        unknown = views - set(VIEWS)
        if unknown:
            raise ValueError(f"role {role!r} lists unknown views {sorted(unknown)}")
    for username, user in raw["users"].items():
        if user["role"] not in roles:
            raise ValueError(f"user {username!r} has unknown role {user['role']!r}")
    for group, role in raw.get("sso_groups", {}).items():
        if role not in roles:
            raise ValueError(f"SSO group {group!r} maps to unknown role {role!r}")
    return AccessConfig(roles, raw["users"], raw.get("sso_groups", {}))


def user_from_config(access: AccessConfig, username: str) -> User | None:
    account = access.users.get(username)
    if account is None:
        return None
    role = account["role"]
    return User(username, account.get("name", username), role, access.roles[role])


def secret(name: str) -> str | None:
    """A secret from the environment, or from the local .env file in development.

    pydantic-settings reads .env only for the fields it declares; account passwords are
    named in dashboard_users.yaml instead, so they are looked up here the same way.
    """
    value = os.environ.get(name)
    if value is None and Path(".env").exists():
        value = dotenv_values(".env").get(name)
    return value or None


def check_password(access: AccessConfig, username: str, password: str) -> User | None:
    """The user if the password matches the one in their environment variable."""
    account = access.users.get(username)
    if account is None:
        return None
    expected = secret(account["password_env"])
    if not expected or not hmac.compare_digest(expected.encode(), password.encode()):
        return None
    return user_from_config(access, username)


def user_from_sso_headers(access: AccessConfig) -> User | None:
    """The single-sign-on hook: identity and groups asserted by the trusted proxy."""
    username = request.headers.get("X-Forwarded-User")
    if not username:
        return None
    groups = {g.strip() for g in request.headers.get("X-Forwarded-Groups", "").split(",")}
    for group, role in access.sso_groups.items():  # first listed group wins
        if group in groups:
            return User(username, username, role, access.roles[role])
    return None  # signed in, but in no group with access to the dashboard


def can_view(view: str) -> bool:
    """For callbacks: may the signed-in user see this view?"""
    return bool(current_user and current_user.is_authenticated and current_user.can_view(view))
