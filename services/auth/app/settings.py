"""Налаштування Auth зі змінних оточення."""

import os
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class AuthSettings:
    google_client_id: str
    access_ttl: int
    refresh_ttl_days: int
    cookie_secure: bool
    cookie_path: str
    bootstrap_dispatcher_email: str | None
    dev_login_enabled: bool


def load_auth_settings(env: Mapping[str, str] = os.environ) -> AuthSettings:
    return AuthSettings(
        google_client_id=env.get("GOOGLE_CLIENT_ID", ""),
        access_ttl=int(env.get("ACCESS_TOKEN_TTL_SECONDS", "900")),
        refresh_ttl_days=int(env.get("REFRESH_TOKEN_TTL_DAYS", "14")),
        cookie_secure=env.get("AUTH_COOKIE_SECURE", "true").lower() != "false",
        cookie_path=env.get("AUTH_COOKIE_PATH", "/api/auth"),
        bootstrap_dispatcher_email=(env.get("AUTH_BOOTSTRAP_DISPATCHER_EMAIL") or "").strip().lower() or None,
        dev_login_enabled=env.get("AUTH_DEV_LOGIN_ENABLED", "false").lower() == "true",
    )
