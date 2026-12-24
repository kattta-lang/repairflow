"""Спільне для тестів сервісу Призначення: сталі й обгортка над сервісом."""

import json
import uuid
from datetime import datetime, timedelta, timezone

CID = "3f1c2a9e-7b4d-4e8a-9c1f-0a2b3c4d5e6f"
# Завантаження враховує лише майбутні наряди.
DAY = (datetime.now(timezone.utc) + timedelta(days=2)).date().isoformat()
WINDOW = {"from": f"{DAY}T09:00:00Z", "to": f"{DAY}T18:00:00Z"}
SLOT = {"from": f"{DAY}T10:00:00Z", "to": f"{DAY}T12:00:00Z"}


class Service:
    def __init__(self, app, client, make_token):
        self.app = app
        self.client = client
        self.pool = app.state.pool
        self.make_token = make_token

    # ── вхід: повідомлення й HTTP ────────────────────────────────────────────
    async def deliver(self, routing_key, payload, correlation_id=CID, message_id=None):
        return await self.client.post(
            "/internal/messages",
            json={
                "routing_key": routing_key,
                "message_id": str(message_id or uuid.uuid4()),
                "correlation_id": correlation_id,
                "payload": payload,
            },
        )

    async def call(self, method, path, role, sub=None, **kwargs):
        token = self.make_token(sub=sub or uuid.uuid4(), role=role)
        return await self.client.request(method, path, headers={"Authorization": f"Bearer {token}"}, **kwargs)

    # ── вихід: стан і надіслані повідомлення ─────────────────────────────────
    async def row(self, request_id):
        return await self.pool.fetchrow("SELECT * FROM assignment WHERE request_id = $1", request_id)

    async def sent(self, routing_key):
        rows = await self.pool.fetch("SELECT payload FROM outbox WHERE routing_key = $1 ORDER BY id", routing_key)
        return [json.loads(r["payload"]) for r in rows]

    async def sent_keys(self):
        return [r["routing_key"] for r in await self.pool.fetch("SELECT routing_key FROM outbox ORDER BY id")]

    # ── сценарії-заготовки ───────────────────────────────────────────────────
    async def add_master(self, specializations=("electrical",), districts=("kyivskyi",), active=True, version=1,
                         master_id=None, full_name="Петро Майстер"):
        master_id = master_id or uuid.uuid4()
        r = await self.deliver("master.updated", {
            "master_id": str(master_id), "version": version, "full_name": full_name, "phone": "+380501112233",
            "specializations": list(specializations), "districts": list(districts), "active": active,
        })
        assert r.status_code == 200, r.text
        return master_id

    async def create_request(self, **overrides):
        request_id = uuid.uuid4()
        payload = {
            "request_id": str(request_id), "work_type": "electrical", "urgency": "normal",
            "district": "kyivskyi", "address": "вул. Сумська, 1", "description": "Не працює розетка",
            "preferred_window": WINDOW, "created_at": "2026-11-30T12:00:00Z",
        }
        payload.update(overrides)
        r = await self.deliver("request.created", payload)
        assert r.status_code == 200, r.text
        return request_id

    def ids(self, a):
        return {"assignment_id": str(a["id"]), "attempt": a["attempt"], "request_id": str(a["request_id"])}

    async def reserve_slot(self, request_id, master_id):
        a = await self.row(request_id)
        r = await self.deliver("slot.reserved", {
            **self.ids(a), "master_id": str(master_id), "slot_id": str(uuid.uuid4()), "slot": SLOT,
        })
        assert r.status_code == 200, r.text

    async def reserve_materials(self, request_id):
        a = await self.row(request_id)
        r = await self.deliver("materials.reserved", {
            **self.ids(a), "reservation_id": str(uuid.uuid4()), "items": [],
        })
        assert r.status_code == 200, r.text

    async def released(self, request_id, resource):
        a = await self.row(request_id)
        r = await self.deliver(f"{resource}.released", {"assignment_id": str(a["id"]), "attempt": a["attempt"]})
        assert r.status_code == 200, r.text

    async def issued(self, master_id=None, **request):
        """Заявка, доведена до виданого наряду. Повертає (request_id, master_id)."""
        master_id = master_id or await self.add_master()
        request_id = await self.create_request(**request)
        await self.reserve_slot(request_id, master_id)
        await self.reserve_materials(request_id)
        assert (await self.row(request_id))["state"] == "ISSUED"
        return request_id, master_id
