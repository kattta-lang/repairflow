# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""Наскрізний correlation ID.

Шлюз гарантує заголовок X-Correlation-Id на кожному запиті ззовні.
Middleware кладе його в контекст запиту: звідти він потрапляє в кожен
рядок логу й у кожне повідомлення, яке сервіс надсилає. Значення ззовні
не довірене — приймається лише UUID, інакше генерується нове. Формат
завжди канонічний (8-4-4-4-12, малі літери): один запит — один рядок для
пошуку в логах усіх сервісів.
"""

import json
import logging
import re
import uuid
from contextvars import ContextVar, Token
from opentelemetry import trace

log = logging.getLogger(__name__)

CORRELATION_HEADER = "X-Correlation-Id"
_VALID = re.compile(r"^[0-9a-fA-F-]{32,36}$")
_current: ContextVar[str] = ContextVar("correlation_id", default="")


def new_correlation_id() -> str:
    return str(uuid.uuid4())


def get_correlation_id() -> str:
    """Поточний correlation ID; поза запитом — порожній рядок."""
    return _current.get()


def set_correlation_id(value: str) -> Token:
    return _current.set(value)


def accept_or_new(value: str | None) -> str:
    """Приймає значення ззовні, лише якщо це справді UUID.

    Він потрапляє в колонку UUID таблиці outbox — значення, яке PostgreSQL
    не прийме як UUID, зламало б запис повідомлення.
    """
    if value and _VALID.match(value):
        try:
            return str(uuid.UUID(value))
        except ValueError:
            pass
    return new_correlation_id()


class CorrelationMiddleware:
    """ASGI middleware: correlation ID у контекст і в заголовок відповіді.

    Вона ж — остання межа для неочікуваних винятків: Starlette обробляє їх
    поза всіма middleware, де correlation ID уже втрачено. Тут відповідь
    500 ще отримує і заголовок, і correlation_id у тілі.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        raw = dict(scope.get("headers") or []).get(CORRELATION_HEADER.lower().encode())
        cid = accept_or_new(raw.decode("latin-1") if raw else None)
        token = set_correlation_id(cid)
        trace.get_current_span().set_attribute("repairflow.correlation_id", cid)

        started = False

        async def send_with_header(message):
            nonlocal started
            if message["type"] == "http.response.start":
                started = True
                headers = [h for h in message.get("headers", []) if h[0].lower() != CORRELATION_HEADER.lower().encode()]
                headers.append((CORRELATION_HEADER.encode(), cid.encode()))
                message = {**message, "headers": headers}
            await send(message)

        try:
            await self.app(scope, receive, send_with_header)
        except Exception:
            log.exception("необроблений виняток")
            if started:
                raise
            body = json.dumps(
                {"error": "internal_error", "message": "Внутрішня помилка сервісу", "correlation_id": cid},
                ensure_ascii=False,
            ).encode()
            await send_with_header({
                "type": "http.response.start",
                "status": 500,
                "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())],
            })
            await send({"type": "http.response.body", "body": body})
        finally:
            _current.reset(token)
