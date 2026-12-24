# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Споживач AMQP: недоступна база — чекати, помилка в повідомленні — у DLQ."""

import json
from datetime import datetime, timezone
from types import SimpleNamespace
from uuid import uuid4

import asyncpg
import pytest

from app.core.amqp import AmqpConsumer
from app.core.messaging import MessageRejected


class Incoming:
    """Повідомлення брокера: фіксує, чим завершилася обробка."""

    def __init__(self):
        self.routing_key, self.type, self.app_id = "order.issued", "OrderIssued", "assignment"
        self.message_id, self.correlation_id = str(uuid4()), str(uuid4())
        self.content_type, self.headers = "application/json", {"schema_version": 1}
        self.timestamp, self.body = datetime.now(timezone.utc), json.dumps({"n": 1}).encode()
        self.result = None

    async def ack(self):
        self.result = "ack"

    async def reject(self, requeue):
        self.result = "requeue" if requeue else "dead"


class FlakyPool:
    """Пул, що кілька разів поспіль не може дати з'єднання."""

    def __init__(self, pool, errors):
        self.pool, self.errors = pool, list(errors)

    def acquire(self, *args, **kwargs):
        if self.errors:
            raise self.errors.pop(0)
        return self.pool.acquire(*args, **kwargs)


def make_consumer(pool, handler, monkeypatch):
    pauses = []

    async def pause(seconds):
        pauses.append(seconds)

    monkeypatch.setattr("app.core.amqp.asyncio.sleep", pause)
    consumer = AmqpConsumer(pool, SimpleNamespace(), {"order.issued": handler}, "requests")
    return consumer, pauses


@pytest.mark.parametrize("error", [ConnectionRefusedError(), asyncpg.CannotConnectNowError("starting up")])
async def test_message_waits_until_database_returns(migrated_pool, monkeypatch, error):
    handled = []

    async def handler(conn, message):
        handled.append(message.payload)

    consumer, pauses = make_consumer(FlakyPool(migrated_pool, [error] * 8), handler, monkeypatch)
    incoming = Incoming()
    await consumer.receive(incoming)
    assert incoming.result == "ack" and handled == [{"n": 1}]
    assert len(pauses) == 8 and max(pauses) <= 30


async def test_failing_handler_still_goes_to_dlq_after_three_attempts(migrated_pool, monkeypatch):
    calls = []

    async def handler(conn, message):
        calls.append(1)
        raise RuntimeError("помилка в коді обробника")

    consumer, _ = make_consumer(migrated_pool, handler, monkeypatch)
    incoming = Incoming()
    await consumer.receive(incoming)
    assert incoming.result == "dead" and len(calls) == 3
    assert await migrated_pool.fetchval("SELECT count(*) FROM processed_message") == 0


async def test_rejected_message_is_not_retried(migrated_pool, monkeypatch):
    async def handler(conn, message):
        raise MessageRejected("не та схема")

    consumer, pauses = make_consumer(migrated_pool, handler, monkeypatch)
    incoming = Incoming()
    await consumer.receive(incoming)
    assert incoming.result == "dead" and not pauses
