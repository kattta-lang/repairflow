"""Фікстури тестів сервісу Призначення.

Тести працюють через межу сервісу: повідомлення надходять на
/internal/messages, дії людей — HTTP-запитами з токеном, а результат
перевіряється в базі та в outbox (що сервіс надіслав би іншим).
"""

import httpx
import pytest

from app.core.config import load_settings
from app.main import create_app
from app.saga import SagaConfig
from tests.svc.helpers import Service

@pytest.fixture
def saga_config():
    return SagaConfig(max_attempts=3, confirm_timeout_seconds=900)


@pytest.fixture
async def make_service(db_url, test_key_source, make_token):
    stack = []

    async def factory(config):
        settings = load_settings({
            "SERVICE_NAME": "assignment", "DATABASE_URL": db_url, "RABBITMQ_URL": "",
            # Доставку в тестах не чекаємо: перевіряється вміст outbox.
            "OUTBOX_POLL_SECONDS": "3600",
        })
        app = create_app(settings, config, key_source_factory=lambda s, pool: test_key_source)
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        stack.append((client, lifespan))
        return Service(app, client, make_token)

    yield factory
    for client, lifespan in reversed(stack):
        await client.aclose()
        await lifespan.__aexit__(None, None, None)


@pytest.fixture
async def svc(make_service, saga_config):
    return await make_service(saga_config)
