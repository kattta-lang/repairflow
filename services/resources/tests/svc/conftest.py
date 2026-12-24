"""Власні фікстури Resources: ізольована БД, справжні транзакції та JWT."""

from datetime import datetime, timezone
import json
from uuid import uuid4

import httpx
import pytest

from app.core.config import load_settings
from app.main import create_app


class Service:
    def __init__(self, app, client, make_token):
        self.app, self.client, self.make_token = app, client, make_token

    @property
    def pool(self):
        return self.app.state.pool

    def auth(self, role="dispatcher", sub=None):
        return {"Authorization": "Bearer " + self.make_token(role=role, sub=sub or uuid4())}

    async def master(self, *, active=True, start="08:00", end="18:00"):
        key = str(uuid4())
        r = await self.client.post("/masters", headers=self.auth(), json={"id": key, "full_name": "Тестовий майстер",
            "phone": "+380000000000", "specializations": ["electrical"], "districts": ["kyivskyi"], "active": active})
        assert r.status_code == 201, r.text
        r = await self.client.put(f"/masters/{key}/schedule", headers=self.auth(), json={
            "days": [{"weekday": day, "start_time": start, "end_time": end} for day in range(1, 8)]})
        assert r.status_code == 200, r.text
        return key

    async def material(self, quantity=10):
        r = await self.client.post("/materials", headers=self.auth(), json={"name": "Матеріал", "unit": "шт", "on_hand": quantity})
        assert r.status_code == 201, r.text
        return r.json()["id"]

    def attempt(self, **extra):
        return {"assignment_id": str(uuid4()), "attempt": 1, "request_id": str(uuid4()), **extra}

    async def deliver(self, key, body, message_id=None):
        return await self.client.post("/internal/messages", json={"routing_key": key, "payload": body,
            "message_id": str(message_id or uuid4()), "correlation_id": str(uuid4())})

    async def events(self, key):
        return [json.loads(r["payload"]) for r in await self.pool.fetch("SELECT payload FROM outbox WHERE routing_key=$1 ORDER BY id", key)]

    def slot(self, masters, **extra):
        return self.attempt(candidates=masters, window={"from": "2026-12-01T06:00:00Z", "to": "2026-12-01T14:00:00Z"}, duration_minutes=120, **extra)


@pytest.fixture
async def svc(db_url, test_key_source, make_token, monkeypatch):
    # Вікна в тестах — 1 грудня 2026: годинник сервісу зафіксовано напередодні.
    monkeypatch.setattr("app.handlers.now", lambda: datetime(2026, 11, 30, tzinfo=timezone.utc), raising=False)
    settings = load_settings({"SERVICE_NAME": "resources", "DATABASE_URL": db_url, "RABBITMQ_URL": "", "OUTBOX_POLL_SECONDS": "3600"})
    app = create_app(settings, key_source_factory=lambda s, p: test_key_source)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield Service(app, client, make_token)
