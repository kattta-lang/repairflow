"""Тести власного API використовують окрему тимчасову БД та тестовий JWKS."""

import json
from uuid import uuid4

import httpx
import pytest

from app.core.config import load_settings
from app.main import create_app


class Service:
    def __init__(self, app, client, make_token):
        self.app, self.client, self.make_token = app, client, make_token
        self.owner, self.master, self.assignment = uuid4(), uuid4(), uuid4()

    @property
    def pool(self):
        return self.app.state.pool

    def auth(self, role="client", sub=None):
        return {"Authorization": "Bearer " + self.make_token(role=role, sub=sub or self.owner)}

    async def create(self, **overrides):
        data = {
            "work_type": "electrical", "urgency": "normal", "district": "kyivskyi",
            "address": "Вул. Тестова, 1", "description": "Не працює освітлення",
            "contact_name": "Клієнт", "contact_phone": "+380000000001",
            "preferred_window": {"from": "2026-12-01T08:00:00Z", "to": "2026-12-01T16:00:00Z"},
        }
        data.update(overrides)
        response = await self.client.post("/requests", json=data, headers=self.auth())
        assert response.status_code == 201, response.text
        return response.json()

    def payload(self, request_id, event, attempt=1, **overrides):
        body = {"request_id": str(request_id), "assignment_id": str(self.assignment), "attempt": attempt}
        if event == "order.issued":
            body.update(master={"master_id": str(self.master), "full_name": "Майстер", "phone": "+380000000002"},
                        slot={"from": "2026-12-01T08:00:00Z", "to": "2026-12-01T10:00:00Z"},
                        confirm_deadline="2026-12-01T07:00:00Z")
        elif event == "assignment.failed":
            body.pop("attempt")
            body.update(attempts=attempt, reason="no_candidates")
        else:
            body["master_id"] = str(self.master)
            body["accepted_at" if event == "assignment.accepted" else "occurred_at"] = "2026-12-01T07:00:00Z"
        body.update(overrides)
        return body

    async def deliver(self, request_id, event, attempt=1, message_id=None, **overrides):
        body = self.payload(request_id, event, attempt, **overrides)
        return await self.client.post("/internal/messages", json={
            "routing_key": event, "message_id": str(message_id or uuid4()),
            "correlation_id": str(uuid4()), "payload": body,
        })

    async def row(self, request_id):
        from uuid import UUID
        return await self.pool.fetchrow("SELECT * FROM request WHERE id=$1", UUID(str(request_id)))

    async def events(self):
        return [(row["routing_key"], json.loads(row["payload"])) for row in await self.pool.fetch("SELECT * FROM outbox ORDER BY id")]


@pytest.fixture
async def svc(db_url, test_key_source, make_token):
    settings = load_settings({"SERVICE_NAME": "requests", "DATABASE_URL": db_url, "RABBITMQ_URL": "",
                              "OUTBOX_POLL_SECONDS": "3600"})
    app = create_app(settings, key_source_factory=lambda s, p: test_key_source)
    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            yield Service(app, client, make_token)
