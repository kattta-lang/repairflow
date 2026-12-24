# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""AMQP використовує готову топологію, ті самі конверти й обробники ПЗ3."""

import asyncio
import json
import logging
import re
from datetime import datetime, timezone
from uuid import UUID

import aio_pika
import asyncpg
from opentelemetry import trace
from pydantic import ValidationError

from .correlation import set_correlation_id
from .messaging import COMMANDS, COMMANDS_EXCHANGE, EVENTS_EXCHANGE, Envelope, MessageRejected, TemporaryDeliveryError, receive_message

log = logging.getLogger(__name__)
QUEUES = {"requests": ("requests.events",), "assignment": ("assignment.events",),
          "resources": ("resources.commands", "resources.events"), "auth": (),
          "notifications": ("notifications.events",)}

ATTEMPTS = 3
MAX_PAUSE_SECONDS = 30
# База недоступна: повідомлення справне, тому чекаємо, а не віддаємо його в DLQ.
DATABASE_UNAVAILABLE = (OSError, asyncpg.PostgresConnectionError, asyncpg.CannotConnectNowError,
                        asyncpg.AdminShutdownError, asyncpg.CrashShutdownError, asyncpg.TooManyConnectionsError)


def message_type(routing_key):
    return ''.join(part.capitalize() for part in re.split(r'[._]', routing_key))


def publisher(routing_key):
    if routing_key.startswith('request.'):
        return 'requests'
    if routing_key.startswith(('slot.', 'materials.', 'master.')):
        return 'resources'
    return 'assignment'


class AmqpTransport:
    def __init__(self, channel, service_name="requests"):
        self.channel = channel
        self.service_name = service_name

    async def send(self, routing_key, envelope, *, occurred_at=None):
        try:
            exchange = await self.channel.get_exchange(
                COMMANDS_EXCHANGE if routing_key in COMMANDS else EVENTS_EXCHANGE, ensure=False,
            )
            await asyncio.wait_for(exchange.publish(aio_pika.Message(
                body=json.dumps(envelope['payload'], ensure_ascii=False).encode(),
                content_type="application/json", delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                message_id=envelope["message_id"], correlation_id=envelope["correlation_id"],
                type=message_type(routing_key), app_id=self.service_name,
                timestamp=occurred_at or datetime.now(timezone.utc), headers={'schema_version': 1},
            ), routing_key=routing_key, mandatory=True, timeout=5), timeout=6)
        except Exception:
            # URL брокера та payload не включаються до помилки outbox.
            raise TemporaryDeliveryError("Брокер не підтвердив публікацію") from None


class AmqpConsumer:
    def __init__(self, pool, channel, handlers, service_name):
        self.pool, self.channel, self.handlers = pool, channel, handlers
        self.queue_names = QUEUES[service_name]
        self.subscriptions = []
        self.tasks = set()

    async def start(self):
        await self.channel.set_qos(prefetch_count=10)
        for name in self.queue_names:
            # Пасивна перевірка не створює чергу; RobustChannel запам'ятовує
            # підписку й відновлює її після перепідключення.
            queue = await self.channel.get_queue(name, ensure=True)
            tag = await queue.consume(self.receive)
            self.subscriptions.append((queue, tag))

    async def stop(self):
        for queue, tag in self.subscriptions:
            if not self.channel.is_closed:
                try:
                    await queue.cancel(tag, timeout=5)
                except (aio_pika.AMQPException, asyncio.TimeoutError, ConnectionError):
                    log.warning("не вдалося скасувати підписку під час зупинки")
        if self.tasks:
            done, pending = await asyncio.wait(self.tasks, timeout=15)
            for task in pending:
                task.cancel()
            await asyncio.gather(*pending, return_exceptions=True)

    async def receive(self, incoming):
        task = asyncio.current_task()
        self.tasks.add(task)
        token = None
        try:
            try:
                envelope = Envelope(routing_key=incoming.routing_key,
                                    message_id=incoming.message_id,
                                    correlation_id=str(UUID(incoming.correlation_id)),
                                    payload=json.loads(incoming.body))
                if (incoming.content_type != 'application/json'
                        or incoming.type != message_type(incoming.routing_key)
                        or incoming.app_id != publisher(incoming.routing_key)
                        or incoming.timestamp is None
                        or type(incoming.headers.get('schema_version')) is not int
                        or incoming.headers['schema_version'] != 1):
                    raise MessageRejected("Властивості AMQP не відповідають конверту")
            except (ValidationError, MessageRejected, ValueError, TypeError, AttributeError):
                await incoming.reject(requeue=False)
                return
            token = set_correlation_id(envelope.correlation_id)
            span = trace.get_current_span()
            span.set_attribute("repairflow.correlation_id", envelope.correlation_id)
            span.set_attribute("messaging.message.id", str(envelope.message_id))
            attempt = outages = 0
            while attempt < ATTEMPTS:
                try:
                    await receive_message(self.pool, self.handlers, envelope)
                    await incoming.ack()
                    return
                except MessageRejected:
                    await incoming.reject(requeue=False)
                    return
                except asyncio.CancelledError:
                    raise
                except DATABASE_UNAVAILABLE as exc:
                    # Не рахується як спроба. ACK ще не було: якщо процес
                    # зупиниться, брокер віддасть повідомлення знову.
                    pause = min(2 ** min(outages, 5), MAX_PAUSE_SECONDS)
                    outages += 1
                    log.warning("база недоступна (%s), %s чекає %s с", type(exc).__name__, envelope.message_id, pause)
                    await asyncio.sleep(pause)
                except Exception:
                    attempt += 1
                    log.warning("помилка обробки %s; спроба %s", envelope.message_id, attempt)
                    if attempt < ATTEMPTS:
                        await asyncio.sleep(2 ** (attempt - 1))
            await incoming.reject(requeue=False)
        finally:
            if token is not None:
                token.var.reset(token)
            self.tasks.discard(task)
