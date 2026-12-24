# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Повідомлення між сервісами: outbox, доставка, прийом.

Надсилання. Сервіс викликає publish() у тій самій транзакції, що змінює
стан: повідомлення потрапляє в outbox разом зі зміною або не потрапляє
зовсім. Фонова OutboxRelay доставляє записи outbox отримувачам.
    ПЗ3: HTTP POST на /internal/messages отримувача (HttpTransport).
    ПЗ4: публікація в RabbitMQ — змінюється лише транспорт.

Прийом. internal_router() приймає повідомлення: запис message_id у
processed_message і обробник — одна транзакція, тож повторна доставка не
обробляється двічі. Обробник отримує з'єднання й Message:

    async def on_request_created(conn, msg: Message) -> None: ...
    HANDLERS = {"request.created": on_request_created}

Неприйнятне повідомлення (не та схема, порушені інваріанти) — raise
MessageRejected: відправник більше його не надсилає. Повідомлення, яке за
контрактом адресоване цьому сервісу, але обробника для нього ще немає,
отримує 503 handler_not_ready: відправник повторюватиме, доки обробник
не з'явиться.
"""

import asyncio
import json
import logging
import uuid
from collections.abc import Awaitable, Callable, Mapping
from dataclasses import dataclass

import asyncpg
import httpx
from opentelemetry import propagate, trace
from fastapi import APIRouter, Request
from pydantic import BaseModel

from .correlation import CORRELATION_HEADER, accept_or_new, get_correlation_id, new_correlation_id, set_correlation_id
from .db import transaction
from .errors import ApiError

log = logging.getLogger(__name__)

EVENTS_EXCHANGE = "repairflow.events"
COMMANDS_EXCHANGE = "repairflow.commands"

# Хто отримує кожне повідомлення — docs/contracts.md, розділ 4.
RECIPIENTS: dict[str, tuple[str, ...]] = {
    "request.created": ("assignment",),
    "request.cancelled": ("assignment",),
    "request.closed": ("resources", "assignment"),
    "reserve.slot": ("resources",),
    "reserve.materials": ("resources",),
    "release.slot": ("resources",),
    "release.materials": ("resources",),
    "slot.reserved": ("assignment",),
    "slot.reservation_failed": ("assignment",),
    "slot.released": ("assignment",),
    "materials.reserved": ("assignment",),
    "materials.reservation_failed": ("assignment",),
    "materials.released": ("assignment",),
    "master.updated": ("assignment",),
    "order.issued": ("requests",),
    "assignment.accepted": ("requests",),
    "assignment.rejected": ("requests",),
    "assignment.expired": ("requests",),
    "assignment.failed": ("requests",),
}
COMMANDS = frozenset({"reserve.slot", "reserve.materials", "release.slot", "release.materials"})


@dataclass(frozen=True)
class Message:
    routing_key: str
    message_id: uuid.UUID
    correlation_id: str
    payload: dict


Handler = Callable[[asyncpg.Connection, Message], Awaitable[None]]


class MessageRejected(Exception):
    """Повідомлення неприйнятне остаточно: повторна доставка не допоможе."""


class PermanentDeliveryError(Exception):
    """Отримувач відхилив повідомлення (4xx) — більше не надсилаємо."""


class TemporaryDeliveryError(Exception):
    """Отримувач недоступний чи впав (5xx, мережа) — спробуємо пізніше."""


async def publish(conn: asyncpg.Connection, routing_key: str, payload: dict) -> uuid.UUID:
    """Записує повідомлення в outbox у транзакції виклику; повертає message_id."""
    if routing_key not in RECIPIENTS:
        raise ValueError(f"routing key {routing_key!r} немає в контракті")
    message_id = uuid.uuid4()
    correlation_id = uuid.UUID(get_correlation_id() or new_correlation_id())
    exchange = COMMANDS_EXCHANGE if routing_key in COMMANDS else EVENTS_EXCHANGE
    carrier = {}
    propagate.inject(carrier)
    carrier = {k: v for k, v in carrier.items() if k in {"traceparent", "tracestate"}}
    await conn.execute(
        """INSERT INTO outbox (message_id, correlation_id, exchange, routing_key, payload, trace_context)
           VALUES ($1, $2, $3, $4, $5::jsonb, $6::jsonb)""",
        message_id,
        correlation_id,
        exchange,
        routing_key,
        json.dumps(payload, ensure_ascii=False),
        json.dumps(carrier),
    )
    return message_id


class HttpTransport:
    """Доставка на ПЗ3: HTTP POST кожному отримувачу з контракту."""

    def __init__(self, client: httpx.AsyncClient, url_template: str = "http://{service}:8000/internal/messages"):
        self.client = client
        self.url_template = url_template

    async def send(self, routing_key: str, envelope: dict, *, occurred_at=None) -> None:
        """Надсилає кожному отримувачу; відмова одного не зупиняє інших.

        Є тимчасова відмова — повтор усього повідомлення (ті, хто вже
        отримав, відкинуть дублікат за message_id). Лише остаточні — 4xx.
        """
        temporary, permanent = [], []
        for service in RECIPIENTS[routing_key]:
            url = self.url_template.format(service=service)
            try:
                response = await self.client.post(
                    url, json=envelope, headers={CORRELATION_HEADER: envelope["correlation_id"]}
                )
            except httpx.HTTPError as exc:
                temporary.append(f"{service}: {exc!r}")
                continue
            if 400 <= response.status_code < 500:
                permanent.append(f"{service}: {response.status_code} {response.text[:300]}")
            elif response.status_code >= 500:
                temporary.append(f"{service}: {response.status_code} {response.text[:300]}")
        if temporary:
            raise TemporaryDeliveryError("; ".join(temporary + permanent))
        if permanent:
            raise PermanentDeliveryError("; ".join(permanent))


class OutboxRelay:
    """Фонова доставка outbox.

    Кожне повідомлення спершу «бронюється» короткою транзакцією: FOR UPDATE
    SKIP LOCKED і next_attempt_at = зараз + lease_seconds. Надсилання йде
    вже поза транзакцією — з'єднання з базою не тримається, поки отримувач
    відповідає, а інший екземпляр relay не візьме заброньоване. Якщо процес
    упав посеред надсилання, бронь спливає й повідомлення піде знову
    (отримувач відкине дублікат за message_id).

    Тимчасова помилка — затримка 2, 4, 8 … до 60 с від моменту спроби;
    остаточна (4xx) — failed_at, повідомлення лишається для розбору.
    """

    def __init__(
        self,
        pool: asyncpg.Pool,
        transport: HttpTransport,
        poll_seconds: float,
        batch: int = 50,
        lease_seconds: float = 30.0,
    ):
        self.pool = pool
        self.transport = transport
        self.poll_seconds = poll_seconds
        self.batch = batch
        self.lease_seconds = lease_seconds
        self._task: asyncio.Task | None = None
        self._stop = asyncio.Event()

    async def _claim(self) -> asyncpg.Record | None:
        return await self.pool.fetchrow(
            """WITH next AS (
                   SELECT id FROM outbox
                    WHERE published_at IS NULL AND failed_at IS NULL AND next_attempt_at <= clock_timestamp()
                    ORDER BY id
                    LIMIT 1
                      FOR UPDATE SKIP LOCKED)
               UPDATE outbox o
                  SET next_attempt_at = clock_timestamp() + make_interval(secs => $1)
                 FROM next
                WHERE o.id = next.id
            RETURNING o.id, o.message_id, o.correlation_id, o.routing_key, o.payload, o.created_at, o.trace_context""",
            self.lease_seconds,
        )

    async def _deliver(self, row: asyncpg.Record) -> bool:
        # Логи доставки — з correlation ID повідомлення, як і логи запиту,
        # що його створив.
        token = set_correlation_id(str(row["correlation_id"]))
        try:
            parent = propagate.extract(json.loads(row["trace_context"]))
            with trace.get_tracer(__name__).start_as_current_span(
                "outbox " + row["routing_key"], context=parent, kind=trace.SpanKind.PRODUCER,
                attributes={"repairflow.correlation_id": str(row["correlation_id"]),
                            "messaging.message.id": str(row["message_id"])},
            ):
                return await self._send_and_record(row)
        finally:
            token.var.reset(token)

    async def _send_and_record(self, row: asyncpg.Record) -> bool:
        envelope = {
            "routing_key": row["routing_key"],
            "message_id": str(row["message_id"]),
            "correlation_id": str(row["correlation_id"]),
            "payload": json.loads(row["payload"]),
        }
        try:
            await self.transport.send(row["routing_key"], envelope, occurred_at=row["created_at"])
        except PermanentDeliveryError as exc:
            log.error("повідомлення %s відхилено остаточно: %s", row["message_id"], exc)
            await self.pool.execute(
                "UPDATE outbox SET failed_at = clock_timestamp(), last_error = $2 WHERE id = $1", row["id"], str(exc)
            )
            return False
        except TemporaryDeliveryError as exc:
            log.warning("повідомлення %s не доставлено, повтор пізніше: %s", row["message_id"], exc)
            await self.pool.execute(
                """UPDATE outbox
                      SET attempts = attempts + 1,
                          next_attempt_at = clock_timestamp() + make_interval(secs => least(power(2, attempts + 1), 60)),
                          last_error = $2
                    WHERE id = $1""",
                row["id"],
                str(exc),
            )
            return False
        await self.pool.execute(
            "UPDATE outbox SET published_at = clock_timestamp(), last_error = NULL WHERE id = $1", row["id"]
        )
        return True

    async def run_once(self) -> int:
        """Одна пачка: до batch повідомлень, кожне — бронь, надсилання, результат."""
        delivered = 0
        for _ in range(self.batch):
            if self._stop.is_set():
                break
            row = await self._claim()
            if row is None:
                break
            delivered += await self._deliver(row)
        return delivered

    def start(self) -> None:
        self._stop.clear()
        self._task = asyncio.create_task(self._loop())

    async def stop(self, timeout_seconds: float = 10) -> None:
        self._stop.set()
        if self._task is not None:
            try:
                await asyncio.wait_for(self._task, timeout=timeout_seconds)
            except asyncio.TimeoutError:
                log.warning("доставку перервано під час зупинки; outbox залишено для повтору")

    async def _loop(self) -> None:
        while not self._stop.is_set():
            try:
                await self.run_once()
            except Exception:
                log.exception("помилка доставки outbox")
            try:
                await asyncio.wait_for(self._stop.wait(), timeout=self.poll_seconds)
            except asyncio.TimeoutError:
                pass


class Envelope(BaseModel):
    routing_key: str
    message_id: uuid.UUID
    correlation_id: str
    payload: dict


async def receive_message(pool, handlers, envelope):
    handler = handlers.get(envelope.routing_key)
    if handler is None:
        raise MessageRejected("Обробник повідомлення відсутній")
    message = Message(envelope.routing_key, envelope.message_id,
                      accept_or_new(envelope.correlation_id), envelope.payload)
    token = set_correlation_id(message.correlation_id)
    try:
        async with transaction(pool) as conn:
            fresh = await conn.fetchval(
                "INSERT INTO processed_message (message_id) VALUES ($1) ON CONFLICT DO NOTHING RETURNING message_id",
                message.message_id,
            )
            if fresh is None:
                return {"status": "duplicate"}
            await handler(conn, message)
        return {"status": "processed"}
    finally:
        token.var.reset(token)


def internal_router(handlers: Mapping[str, Handler]) -> APIRouter:
    router = APIRouter()

    @router.post("/internal/messages", include_in_schema=False)
    async def receive(envelope: Envelope, request: Request):
        if request.app.state.settings.messaging_transport == "amqp":
            # Повідомлення приймає лише брокер з його правами користувачів.
            raise ApiError(404, "not_found", "Не знайдено")
        handler = handlers.get(envelope.routing_key)
        if handler is None:
            service = request.app.state.settings.service_name
            if service in RECIPIENTS.get(envelope.routing_key, ()):
                # Наше за контрактом, але обробник ще не написано: тимчасова
                # відмова — повідомлення дочекається в outbox відправника.
                raise ApiError(503, "handler_not_ready", f"Обробник {envelope.routing_key} ще не готовий")
            raise ApiError(422, "unknown_routing_key", f"Сервіс не обробляє {envelope.routing_key}")
        try:
            return await receive_message(request.app.state.pool, handlers, envelope)
        except MessageRejected as exc:
            raise ApiError(422, "message_rejected", str(exc))

    return router
