# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""AMQP використовує готову топологію, ті самі конверти й обробники ПЗ3."""

import asyncio
import json
import logging

import aio_pika
from pydantic import ValidationError

from .correlation import set_correlation_id
from .messaging import COMMANDS, COMMANDS_EXCHANGE, EVENTS_EXCHANGE, Envelope, MessageRejected, TemporaryDeliveryError, receive_message

log = logging.getLogger(__name__)
QUEUES = {"requests": ("requests.events",), "assignment": ("assignment.events",),
          "resources": ("resources.commands", "resources.events"), "auth": ()}


class AmqpTransport:
    def __init__(self, channel):
        self.channel = channel

    async def send(self, routing_key, envelope):
        try:
            exchange = await self.channel.get_exchange(
                COMMANDS_EXCHANGE if routing_key in COMMANDS else EVENTS_EXCHANGE, ensure=False,
            )
            await asyncio.wait_for(exchange.publish(aio_pika.Message(
                body=json.dumps(envelope, ensure_ascii=False).encode(),
                content_type="application/json", delivery_mode=aio_pika.DeliveryMode.PERSISTENT,
                message_id=envelope["message_id"], correlation_id=envelope["correlation_id"],
                type=routing_key,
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
                envelope = Envelope.model_validate_json(incoming.body)
                if (incoming.routing_key != envelope.routing_key
                        or incoming.message_id != str(envelope.message_id)
                        or incoming.correlation_id != envelope.correlation_id):
                    raise MessageRejected("Властивості AMQP не відповідають конверту")
            except (ValidationError, MessageRejected):
                await incoming.reject(requeue=False)
                return
            token = set_correlation_id(envelope.correlation_id)
            for attempt in range(3):
                try:
                    await receive_message(self.pool, self.handlers, envelope)
                    await incoming.ack()
                    return
                except MessageRejected:
                    await incoming.reject(requeue=False)
                    return
                except asyncio.CancelledError:
                    raise
                except Exception:
                    log.warning("помилка обробки %s; спроба %s", envelope.message_id, attempt + 1)
                    if attempt < 2:
                        await asyncio.sleep(2 ** attempt)
            await incoming.reject(requeue=False)
        finally:
            if token is not None:
                token.var.reset(token)
            self.tasks.discard(task)
