# Шаблон сервісу (templates/service). У сервісах цей файл згенеровано — не редагувати.
"""build_app(): каркас FastAPI, однаковий для кожного сервісу.

Сервіс передає лише своє — роутери, обробники повідомлень і, за потреби,
дію на старті:

    app = build_app(title="RepairFlow · Заявки", routers=[router], handlers=HANDLERS)

Решту дає шаблон:
    /health     liveness: процес живий
    /ready      readiness: база (і брокер, якщо налаштований) доступні
    /metrics    метрики Prometheus (назовні закриті шлюзом)
    /whoami     хто я за токеном — для перевірки входу й ролей
    /internal/messages   прийом повідомлень від інших сервісів
а також correlation ID, єдиний формат помилок, JSON-логи, міграції на
старті й фонова доставка outbox.
"""

from collections.abc import Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager
import os
from pathlib import Path

import aio_pika
import asyncpg
import httpx
from fastapi import APIRouter, Depends, FastAPI
from fastapi.responses import JSONResponse
from prometheus_client import CollectorRegistry, GCCollector, PlatformCollector, ProcessCollector
from prometheus_fastapi_instrumentator import Instrumentator

from .config import Settings, load_settings
from .correlation import CorrelationMiddleware
from .db import create_pool
from .errors import install_error_handlers
from .log import setup_logging
from .messaging import Handler, HttpTransport, OutboxRelay, internal_router
from .migrations import apply_migrations
from .security import JwksKeySource, KeySource, Principal, TokenVerifier, current_principal
from .amqp import AmqpConsumer, AmqpTransport
from .tracing import configure_tracing

# Корінь сервісу: /app у контейнері; міграції — /app/migrations.
SERVICE_ROOT = Path(__file__).resolve().parents[2]

KeySourceFactory = Callable[[Settings, asyncpg.Pool], KeySource]


def build_app(
    *,
    title: str,
    routers: Sequence[APIRouter] = (),
    handlers: Mapping[str, Handler] | None = None,
    key_source_factory: KeySourceFactory | None = None,
    on_startup: Callable[[FastAPI], Awaitable[None]] | None = None,
    on_shutdown: Callable[[FastAPI], Awaitable[None]] | None = None,
    settings: Settings | None = None,
) -> FastAPI:
    @asynccontextmanager
    async def lifespan(app: FastAPI):
        s = settings or load_settings()
        setup_logging(s.service_name, s.log_level)
        app.state.settings = s
        app.state.pool = await create_pool(s.database_url)
        broker = None
        http = httpx.AsyncClient(timeout=s.internal_timeout_seconds)
        relay = None
        consumer = None
        channel = None
        started = False
        try:
            await apply_migrations(app.state.pool, SERVICE_ROOT / "migrations")
            source = key_source_factory(s, app.state.pool) if key_source_factory else JwksKeySource(s.jwks_url)
            app.state.verifier = TokenVerifier(source, s.jwt_issuer, s.jwt_audience)
            if s.rabbitmq_url:
                broker = await aio_pika.connect_robust(s.rabbitmq_url)
            app.state.broker = broker
            if on_startup is not None:
                await on_startup(app)
            started = True
            transport = HttpTransport(http)
            if s.messaging_transport == "amqp":
                channel = await broker.channel(publisher_confirms=True, on_return_raises=True)
                transport = AmqpTransport(channel, s.service_name)
                consumer_channel = await broker.channel()
                consumer = AmqpConsumer(app.state.pool, consumer_channel, handlers or {}, s.service_name)
                await consumer.start()
            app.state.consumer = consumer
            app.state.stopping = False
            relay = OutboxRelay(app.state.pool, transport, s.outbox_poll_seconds)
            relay.start()
            yield
        finally:
            try:
                app.state.stopping = True
                if consumer is not None:
                    await consumer.stop()
                if relay is not None:
                    await relay.stop()
                # on_shutdown — поки пул і брокер ще відкриті.
                if started and on_shutdown is not None:
                    await on_shutdown(app)
            finally:
                await http.aclose()
                if broker is not None:
                    await broker.close()
                await app.state.pool.close()

    app = FastAPI(title=title, lifespan=lifespan)
    install_error_handlers(app)

    @app.get("/health", include_in_schema=False)
    async def health():
        return {"service": app.state.settings.service_name, "status": "alive"}

    @app.get("/ready", include_in_schema=False)
    async def ready():
        checks = {"database": False}
        try:
            async with app.state.pool.acquire() as conn:
                await conn.fetchval("SELECT 1")
            checks["database"] = True
        except Exception:
            pass
        if app.state.settings.rabbitmq_url:
            checks["broker"] = bool(app.state.broker and not app.state.broker.is_closed
                                    and app.state.broker.connected.is_set())
        if app.state.settings.messaging_transport == "amqp":
            checks["consumer"] = bool(app.state.consumer and not app.state.consumer.channel.is_closed)
        ok = all(checks.values()) and not app.state.stopping
        return JSONResponse(
            status_code=200 if ok else 503,
            content={"service": app.state.settings.service_name, "ready": ok, "checks": checks},
        )

    @app.get("/whoami")
    async def whoami(principal: Principal = Depends(current_principal)):
        return {"service": app.state.settings.service_name, "user_id": str(principal.id), "role": principal.role}

    app.include_router(internal_router(handlers or {}))
    for router in routers:
        app.include_router(router)

    # Власний реєстр метрик на застосунок: процесні метрики (пам'ять, CPU)
    # плюс HTTP. Без цього другий build_app в одному процесі (тести) падав
    # би на повторній реєстрації метрик.
    registry = CollectorRegistry()
    ProcessCollector(registry=registry)
    PlatformCollector(registry=registry)
    GCCollector(registry=registry)
    Instrumentator(registry=registry).instrument(app).expose(app, endpoint="/metrics", include_in_schema=False)

    # Останнім доданий middleware — зовнішній. Correlation ID має бути
    # зовнішнім, щоб і помилка в будь-якому іншому middleware отримала його.
    app.add_middleware(CorrelationMiddleware)
    configure_tracing(app, settings.service_name if settings else os.getenv("SERVICE_NAME", "repairflow"))
    return app
