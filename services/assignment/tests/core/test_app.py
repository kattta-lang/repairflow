# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""build_app(): однакові службові ендпоінти й життєвий цикл кожного сервісу."""

import httpx
import pytest

from app.core.app import build_app
from app.core.config import load_settings


@pytest.fixture
async def running(db_url, test_key_source):
    settings = load_settings({"SERVICE_NAME": "probe", "DATABASE_URL": db_url, "RABBITMQ_URL": ""})
    app = build_app(title="probe", settings=settings, key_source_factory=lambda s, pool: test_key_source)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield app, client


async def test_health_ready_without_broker(running):
    _, client = running
    assert (await client.get("/health")).json() == {"service": "probe", "status": "alive"}
    r = await client.get("/ready")
    assert r.status_code == 200
    assert r.json() == {"service": "probe", "ready": True, "checks": {"database": True}}


async def test_whoami_requires_token(running, make_token):
    _, client = running
    r = await client.get("/whoami")
    assert (r.status_code, r.json()["error"]) == (401, "unauthorized")
    token = make_token(sub="7c9e6679-7425-40de-944b-e07fc1f90ae7", role="master")
    r = await client.get("/whoami", headers={"Authorization": f"Bearer {token}"})
    assert r.json() == {"service": "probe", "user_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7", "role": "master"}


async def test_migrations_applied_on_startup(running):
    app, _ = running
    versions = {r["version"] for r in await app.state.pool.fetch("SELECT version FROM schema_migrations")}
    assert {"core/000_outbox.sql", "core/001_outbox_delivery.sql"} <= versions


async def test_metrics_exposed(running):
    _, client = running
    await client.get("/health")
    body = (await client.get("/metrics")).text
    assert "http_requests_total" in body
    assert "process_resident_memory_bytes" in body


async def test_internal_messages_mounted(running):
    _, client = running
    r = await client.post("/internal/messages", json={
        "routing_key": "request.created",
        "message_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
        "correlation_id": "7c9e6679-7425-40de-944b-e07fc1f90ae7",
        "payload": {},
    })
    assert (r.status_code, r.json()["error"]) == (422, "unknown_routing_key")


async def test_on_shutdown_runs_while_pool_is_open(db_url, test_key_source):
    seen = []

    async def on_shutdown(app):
        seen.append(await app.state.pool.fetchval("SELECT 1"))

    settings = load_settings({"SERVICE_NAME": "probe", "DATABASE_URL": db_url, "RABBITMQ_URL": ""})
    app = build_app(
        title="probe", settings=settings, key_source_factory=lambda s, pool: test_key_source, on_shutdown=on_shutdown
    )
    async with app.router.lifespan_context(app):
        assert seen == []
    assert seen == [1]


def test_two_apps_in_one_process():
    # Метрики кожного застосунку — у власному реєстрі: другий build_app не падає.
    build_app(title="a")
    build_app(title="b")


def test_correlation_middleware_is_outermost():
    # Інакше помилка в іншому middleware (метрики) втрачає correlation ID.
    from app.core.correlation import CorrelationMiddleware

    app = build_app(title="order")
    assert app.user_middleware[0].cls is CorrelationMiddleware


async def test_internal_endpoint_is_closed_when_broker_delivers():
    from types import SimpleNamespace

    from fastapi import FastAPI

    from app.core.errors import install_error_handlers
    from app.core.messaging import internal_router

    app = FastAPI()
    install_error_handlers(app)
    app.state.settings = SimpleNamespace(messaging_transport="amqp", service_name="requests")
    app.include_router(internal_router({}))
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
        r = await client.post("/internal/messages", json={
            "routing_key": "order.issued", "message_id": "3f1c2a9e-7b4d-4e8a-9c1f-0a2b3c4d5e6f",
            "correlation_id": "3f1c2a9e-7b4d-4e8a-9c1f-0a2b3c4d5e6f", "payload": {}})
    assert r.status_code == 404
