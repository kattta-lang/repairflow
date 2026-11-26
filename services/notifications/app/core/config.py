# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Налаштування сервісу зі змінних оточення.

Секрети (паролі в DATABASE_URL, RABBITMQ_URL) приходять лише звідси —
у коді й образах їх немає. Обов'язкові: SERVICE_NAME, DATABASE_URL.
"""

import os
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class Settings:
    service_name: str
    database_url: str
    rabbitmq_url: str
    jwks_url: str
    jwt_issuer: str
    jwt_audience: str
    log_level: str
    outbox_poll_seconds: float
    internal_timeout_seconds: float
    messaging_transport: str = "http"


def load_settings(env: Mapping[str, str] = os.environ) -> Settings:
    transport = env.get("MESSAGING_TRANSPORT", "http")
    if transport not in {"http", "amqp"}:
        raise ValueError("MESSAGING_TRANSPORT: очікується http або amqp")
    if transport == "amqp" and not env.get("RABBITMQ_URL"):
        raise ValueError("Для AMQP потрібний RABBITMQ_URL")
    return Settings(
        service_name=env["SERVICE_NAME"],
        database_url=env["DATABASE_URL"],
        rabbitmq_url=env.get("RABBITMQ_URL", ""),
        jwks_url=env.get("AUTH_JWKS_URL", "http://auth:8000/.well-known/jwks.json"),
        jwt_issuer=env.get("JWT_ISSUER", "repairflow-auth"),
        jwt_audience=env.get("JWT_AUDIENCE", "repairflow"),
        log_level=env.get("LOG_LEVEL", "info"),
        outbox_poll_seconds=float(env.get("OUTBOX_POLL_SECONDS", "1.0")),
        internal_timeout_seconds=float(env.get("INTERNAL_TIMEOUT_SECONDS", "5.0")),
        messaging_transport=transport,
    )
