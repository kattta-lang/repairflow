# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Outbox, доставка повідомлень і прийом /internal/messages."""

import asyncio
import json
import logging
import uuid

import httpx
import pytest
from fastapi import FastAPI

from app.core.config import load_settings
from app.core.correlation import CORRELATION_HEADER, CorrelationMiddleware, get_correlation_id, set_correlation_id
from app.core.db import transaction
from app.core.errors import install_error_handlers
from app.core.messaging import (
    RECIPIENTS,
    HttpTransport,
    Message,
    MessageRejected,
    OutboxRelay,
    internal_router,
    publish,
)

CID = "3f1c2a9e-7b4d-4e8a-9c1f-0a2b3c4d5e6f"


def test_recipients_follow_the_contract():
    assert RECIPIENTS["request.created"] == ("assignment",)
    assert RECIPIENTS["reserve.slot"] == ("resources",)
    assert RECIPIENTS["order.issued"] == ("requests",)
    assert RECIPIENTS["request.closed"] == ("resources", "assignment")
    assert len(RECIPIENTS) == 19


async def test_publish_writes_outbox_in_callers_transaction(migrated_pool):
    set_correlation_id(CID)
    with pytest.raises(RuntimeError):
        async with transaction(migrated_pool) as conn:
            await publish(conn, "request.created", {"request_id": "r1"})
            raise RuntimeError("відкат")
    assert await migrated_pool.fetchval("SELECT count(*) FROM outbox") == 0

    async with transaction(migrated_pool) as conn:
        message_id = await publish(conn, "reserve.slot", {"assignment_id": "a1"})
    row = await migrated_pool.fetchrow("SELECT * FROM outbox")
    assert row["message_id"] == message_id
    assert str(row["correlation_id"]) == CID
    assert row["exchange"] == "repairflow.commands"
    assert json.loads(row["payload"]) == {"assignment_id": "a1"}


async def test_publish_unknown_routing_key_is_refused(migrated_pool):
    async with transaction(migrated_pool) as conn:
        with pytest.raises(ValueError):
            await publish(conn, "no.such.key", {})


def relay_with(pool, handler):
    client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
    return OutboxRelay(pool, HttpTransport(client), poll_seconds=0.01)


async def put_message(pool, routing_key="request.created", payload=None):
    set_correlation_id(CID)
    async with transaction(pool) as conn:
        return await publish(conn, routing_key, payload or {"request_id": "r1"})


async def test_relay_delivers_and_marks_published(migrated_pool):
    seen = []

    def handler(request):
        seen.append((str(request.url), json.loads(request.content), request.headers.get(CORRELATION_HEADER)))
        return httpx.Response(200, json={"status": "processed"})

    message_id = await put_message(migrated_pool)
    assert await relay_with(migrated_pool, handler).run_once() == 1
    url, envelope, cid = seen[0]
    assert url == "http://assignment:8000/internal/messages"
    assert envelope == {
        "routing_key": "request.created",
        "message_id": str(message_id),
        "correlation_id": CID,
        "payload": {"request_id": "r1"},
    }
    assert cid == CID
    assert await migrated_pool.fetchval("SELECT published_at IS NOT NULL FROM outbox") is True


async def test_relay_backoff_on_5xx(migrated_pool):
    await put_message(migrated_pool)
    relay = relay_with(migrated_pool, lambda r: httpx.Response(503))
    assert await relay.run_once() == 0
    row = await migrated_pool.fetchrow(
        "SELECT attempts, next_attempt_at > now() AS later, published_at, last_error FROM outbox"
    )
    assert (row["attempts"], row["later"], row["published_at"]) == (1, True, None)
    assert "503" in row["last_error"]
    # До наступної спроби повідомлення не береться.
    assert await relay.run_once() == 0


async def test_slow_failures_back_off_from_their_own_attempt(migrated_pool):
    # Затримка рахується від спроби, а не від початку пачки: інакше після
    # кількох повільних відмов повідомлення одразу «готові» знову.
    async def slow_503(request):
        await asyncio.sleep(1.2)
        return httpx.Response(503)

    await put_message(migrated_pool)
    await put_message(migrated_pool)
    await relay_with(migrated_pool, slow_503).run_once()
    assert await migrated_pool.fetchval("SELECT bool_and(next_attempt_at > clock_timestamp()) FROM outbox") is True


async def test_concurrent_relays_send_each_message_once(migrated_pool):
    sent = []

    async def slow_ok(request):
        sent.append(json.loads(request.content)["message_id"])
        await asyncio.sleep(0.3)
        return httpx.Response(200)

    for _ in range(3):
        await put_message(migrated_pool)
    results = await asyncio.gather(
        relay_with(migrated_pool, slow_ok).run_once(), relay_with(migrated_pool, slow_ok).run_once()
    )
    assert sum(results) == 3
    assert len(sent) == len(set(sent)) == 3


async def test_relay_logs_carry_message_correlation_id(migrated_pool):
    # Рядок логу про невдалу доставку знаходиться тим самим grep, що й запит.
    seen = []

    class Capture(logging.Handler):
        def emit(self, record):
            seen.append(get_correlation_id())

    await put_message(migrated_pool)
    set_correlation_id("")  # relay працює поза запитом
    capture = Capture(level=logging.WARNING)
    logging.getLogger("app.core.messaging").addHandler(capture)
    try:
        await relay_with(migrated_pool, lambda r: httpx.Response(503)).run_once()
    finally:
        logging.getLogger("app.core.messaging").removeHandler(capture)
    assert seen == [CID]
    assert get_correlation_id() == ""


async def test_one_recipient_rejecting_does_not_block_others(migrated_pool, monkeypatch):
    # Повідомлення для кількох отримувачів: відмова одного не скасовує доставку іншим.
    monkeypatch.setitem(RECIPIENTS, "request.closed", ("resources", "assignment"))
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(422 if request.url.host == "resources" else 200)

    await put_message(migrated_pool, "request.closed")
    await relay_with(migrated_pool, handler).run_once()
    assert seen == ["resources", "assignment"]
    assert await migrated_pool.fetchval("SELECT failed_at IS NOT NULL FROM outbox") is True


async def test_temporary_failure_of_one_recipient_retries_the_message(migrated_pool, monkeypatch):
    monkeypatch.setitem(RECIPIENTS, "request.closed", ("resources", "assignment"))
    seen = []

    def handler(request):
        seen.append(request.url.host)
        return httpx.Response(503 if request.url.host == "resources" else 200)

    await put_message(migrated_pool, "request.closed")
    await relay_with(migrated_pool, handler).run_once()
    assert seen == ["resources", "assignment"]
    row = await migrated_pool.fetchrow("SELECT attempts, failed_at, published_at FROM outbox")
    assert (row["attempts"], row["failed_at"], row["published_at"]) == (1, None, None)


async def test_relay_backoff_on_network_error(migrated_pool):
    def handler(request):
        raise httpx.ConnectError("немає з'єднання")

    await put_message(migrated_pool)
    assert await relay_with(migrated_pool, handler).run_once() == 0
    assert await migrated_pool.fetchval("SELECT attempts FROM outbox") == 1


async def test_relay_marks_failed_on_4xx_and_never_resends(migrated_pool):
    calls = 0

    def handler(request):
        nonlocal calls
        calls += 1
        return httpx.Response(422, json={"error": "message_rejected"})

    await put_message(migrated_pool)
    relay = relay_with(migrated_pool, handler)
    await relay.run_once()
    await migrated_pool.execute("UPDATE outbox SET next_attempt_at = now() - interval '1 hour'")
    await relay.run_once()
    assert calls == 1
    assert await migrated_pool.fetchval("SELECT failed_at IS NOT NULL FROM outbox") is True


# ── прийом ───────────────────────────────────────────────────────────────────


@pytest.fixture
async def receiver(migrated_pool):
    await migrated_pool.execute("CREATE TABLE effects (message_id UUID, cid TEXT)")
    calls = []

    async def on_created(conn, msg: Message):
        calls.append(msg)
        await asyncio.sleep(0.05)
        await conn.execute("INSERT INTO effects VALUES ($1, $2)", msg.message_id, msg.correlation_id)

    async def on_rejected(conn, msg: Message):
        raise MessageRejected("немає обов'язкового поля")

    async def on_broken(conn, msg: Message):
        raise RuntimeError("баг")

    app = FastAPI()
    app.add_middleware(CorrelationMiddleware)
    install_error_handlers(app)
    app.state.pool = migrated_pool
    app.state.settings = load_settings({"SERVICE_NAME": "assignment", "DATABASE_URL": "unused"})
    app.include_router(
        internal_router({"request.created": on_created, "request.cancelled": on_rejected, "request.closed": on_broken})
    )
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client, calls, migrated_pool


def envelope(routing_key="request.created", message_id=None):
    return {
        "routing_key": routing_key,
        "message_id": str(message_id or uuid.uuid4()),
        "correlation_id": CID,
        "payload": {"request_id": "r1"},
    }


async def test_receive_processes_once(receiver):
    client, calls, pool = receiver
    env = envelope()
    first = await client.post("/internal/messages", json=env)
    second = await client.post("/internal/messages", json=env)
    assert (first.status_code, first.json()) == (200, {"status": "processed"})
    assert (second.status_code, second.json()) == (200, {"status": "duplicate"})
    assert len(calls) == 1
    assert calls[0].correlation_id == CID
    assert await pool.fetchval("SELECT cid FROM effects") == CID


async def test_concurrent_duplicate_processed_once(receiver):
    client, calls, pool = receiver
    env = envelope()
    results = await asyncio.gather(*(client.post("/internal/messages", json=env) for _ in range(2)))
    assert sorted(r.json()["status"] for r in results) == ["duplicate", "processed"]
    assert await pool.fetchval("SELECT count(*) FROM effects") == 1


async def test_rejected_message_is_422_and_not_marked_processed(receiver):
    client, _, pool = receiver
    env = envelope("request.cancelled")
    r = await client.post("/internal/messages", json=env)
    assert (r.status_code, r.json()["error"]) == (422, "message_rejected")
    assert await pool.fetchval("SELECT count(*) FROM processed_message") == 0


async def test_handler_bug_is_500_and_not_marked_processed(receiver):
    client, _, pool = receiver
    r = await client.post("/internal/messages", json=envelope("request.closed"))
    assert r.status_code == 500
    assert await pool.fetchval("SELECT count(*) FROM processed_message") == 0


@pytest.mark.parametrize("routing_key", ["order.issued", "no.such.key"], ids=["other-recipient", "not-in-contract"])
async def test_unknown_routing_key_is_422(receiver, routing_key):
    client, _, _ = receiver
    r = await client.post("/internal/messages", json=envelope(routing_key))
    assert (r.status_code, r.json()["error"]) == (422, "unknown_routing_key")


async def test_own_message_without_handler_yet_is_temporary_503(receiver):
    # За контрактом slot.reserved — для assignment, але обробник ще не
    # написано: повідомлення має чекати, а не загубитися як відхилене.
    client, _, pool = receiver
    r = await client.post("/internal/messages", json=envelope("slot.reserved"))
    assert (r.status_code, r.json()["error"]) == (503, "handler_not_ready")
    assert await pool.fetchval("SELECT count(*) FROM processed_message") == 0


async def test_invalid_envelope_is_422(receiver):
    client, _, _ = receiver
    r = await client.post("/internal/messages", json={"routing_key": "request.created"})
    assert (r.status_code, r.json()["error"]) == (422, "validation_error")
