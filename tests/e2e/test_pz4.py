"""S1–S5 для AMQP: API шлюзу та справжня брокерна доставка outbox.

Тести створюють власні заявки, користувачів і матеріали; не очищають БД.
Поточний комплект тимчасово замінюється й відновлюється у finally.
Запускати послідовно в локальному демонстраційному середовищі.
"""

import json
import os
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4

import httpx
import pytest

GATEWAY = os.environ["GATEWAY"]
AUTH = os.environ["AUTH_INTERNAL"]
DISPATCHER = os.environ["BOOTSTRAP_DISPATCHER"]
EVIDENCE = []


def wait_for(read, check, label, timeout=90):
    deadline = time.monotonic() + timeout
    last = None
    while time.monotonic() < deadline:
        last = read()
        if check(last):
            return last
        time.sleep(0.3)
    pytest.fail(f"Не дочекалися {label}: {last}")


class Demo:
    def __init__(self, client):
        self.client = client
        self.dispatcher = self.login(DISPATCHER)
        self.prefix = "pz3." + uuid4().hex[:10]
        self.created = []
        self.masters = []
        self.tokens = {}
        self.original_kit = None

    def login(self, email):
        r = httpx.post(AUTH + "/dev/login", json={"email": email}, timeout=15)
        assert r.status_code == 200, f"dev/login: HTTP {r.status_code}"
        return r.json()["access_token"]

    def api(self, method, service, path, body=None, token=None, correlation=None):
        headers = {"Authorization": "Bearer " + (token or self.dispatcher), "X-Correlation-Id": correlation or str(uuid4())}
        r = self.client.request(method, f"/api/{service}{path}", headers=headers, json=body)
        assert 200 <= r.status_code < 300, f"{method} {service}{path}: HTTP {r.status_code} {r.text}"
        return r.json() if r.content else None

    def setup(self):
        client = self.api("POST", "auth", "/users", {"email": self.prefix + ".client@example.com", "role": "client"})
        self.client_token = self.login(client["email"])
        for index in range(2):
            user = self.api("POST", "auth", "/users", {"email": f"{self.prefix}.master{index}@example.com", "role": "master",
                "full_name": f"Майстер ПЗ3 {index + 1}", "phone": f"+38000000100{index}"})
            self.tokens[user["id"]] = self.login(user["email"])
            self.api("POST", "resources", "/masters", {"id": user["id"], "full_name": user["full_name"], "phone": user["phone"],
                "specializations": ["electrical"], "districts": ["kyivskyi"]})
            self.masters.append(user["id"])
            self.api("PUT", "resources", f"/masters/{user['id']}/schedule", {"days": [
                {"weekday": day, "start_time": "08:00", "end_time": "18:00"} for day in range(1, 8)]})
        self.material = self.api("POST", "resources", "/materials", {"sku": self.prefix, "name": "Матеріал перевірки ПЗ3", "unit": "шт", "on_hand": 20})
        self.original_kit = self.api("GET", "resources", "/work-kits/electrical")
        self.api("PUT", "resources", "/work-kits/electrical", {"items": [{"material_id": self.material["id"], "quantity": 2}]})
        start = (datetime.now(timezone.utc) + timedelta(days=2)).replace(hour=7, minute=0, second=0, microsecond=0)
        self.window = {"from": start.isoformat(), "to": (start + timedelta(hours=7)).isoformat()}
        # Проєкція майстрів оновлюється асинхронно через реальний outbox (poll 1 с).
        time.sleep(2)

    def create(self):
        correlation = str(uuid4())
        identity = self.api("GET", "auth", "/me", token=self.client_token, correlation=correlation)
        assert identity["role"] == "client"
        card = self.api("POST", "requests", "/requests", {"work_type": "electrical", "urgency": "normal", "district": "kyivskyi",
            "address": "Харків, вул. Демонстраційна, 3", "description": "Перевірка наскрізного сценарію ПЗ3",
            "contact_name": "Тестовий клієнт", "contact_phone": "+380000002000", "preferred_window": self.window},
            token=self.client_token, correlation=correlation)
        self.created.append(card["id"])
        assert card["correlation_id"] == correlation
        assert card["client_id"] == identity["id"]
        return card["id"]

    def request(self, request_id):
        return self.api("GET", "requests", "/requests/" + request_id, token=self.client_token)

    def assigned(self, request_id, attempt=1):
        card = wait_for(lambda: self.request(request_id), lambda r: r["status"] == "assigned" and r["attempt"] >= attempt, "призначення")
        assert card["master_id"] and card["master_name"] and card["master_phone"] and card["slot"]
        saga = self.api("GET", "assignment", "/assignments/" + card["assignment_id"])
        assert saga["state"] == "ISSUED" and saga["attempt"] == card["attempt"]
        return card

    def stock(self):
        return next(m for m in self.api("GET", "resources", "/materials") if m["id"] == self.material["id"])

    def bookings(self, card):
        query = httpx.QueryParams(self.window)
        rows = self.api("GET", "resources", f"/masters/{card['master_id']}/calendar?{query}")["bookings"]
        return [row for row in rows if row["request_id"] == card["id"]]

    def master_token(self, master_id):
        if master_id not in self.tokens:
            user = next(u for u in self.api("GET", "auth", "/users?role=master") if u["id"] == master_id)
            self.tokens[master_id] = self.login(user["email"])
        return self.tokens[master_id]

    def cancel(self, request_id):
        card = self.request(request_id)
        if card["status"] in {"closed", "cancelled"}:
            return
        self.api("POST", "requests", f"/requests/{request_id}/cancel", token=self.dispatcher, correlation=card["correlation_id"])
        if card["assignment_id"]:
            wait_for(lambda: self.api("GET", "assignment", "/assignments/" + card["assignment_id"]), lambda a: a["state"] == "CANCELLED", "компенсації скасування")

    def cleanup(self):
        # Лише власні незавершені заявки й майстри; історія та дані не видаляються.
        try:
            for request_id in self.created:
                self.cancel(request_id)
            if self.original_kit is not None:
                self.api("PUT", "resources", "/work-kits/electrical", {"items": self.original_kit["items"]})
        finally:
            for master_id in self.masters:
                self.api("PATCH", "resources", "/masters/" + master_id, {"active": False})

    def record(self, scenario, card, **extra):
        for service in ("auth", "requests", "resources", "assignment"):
            assert self.api("GET", service, "/ready")["ready"]
        EVIDENCE.append({"scenario": scenario, "request_id": card["id"], "assignment_id": card["assignment_id"],
            "correlation_id": card["correlation_id"], "status": card["status"], "attempt": card["attempt"], **extra})


@pytest.fixture
def demo():
    with httpx.Client(base_url=GATEWAY, timeout=20) as client:
        demo = Demo(client)
        try:
            demo.setup()
            yield demo
        finally:
            demo.cleanup()


@pytest.fixture(scope="module", autouse=True)
def evidence():
    yield
    path = os.getenv("RF_EVIDENCE")
    if path:
        target = Path(path)
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(json.dumps(EVIDENCE, ensure_ascii=False, indent=2), encoding="utf-8")


def test_s1_create_assign_and_reserve(demo):
    card = demo.assigned(demo.create())
    bookings = demo.bookings(card)
    assert len(bookings) == 1 and bookings[0]["status"] == "reserved"
    assert demo.stock()["reserved"] == 2
    demo.record("S1", card, saga="ISSUED", slot="reserved", materials_reserved=2)


def test_s2_accept_close_and_consume(demo):
    card = demo.assigned(demo.create())
    token = demo.master_token(card["master_id"])
    demo.api("POST", "assignment", f"/assignments/{card['assignment_id']}/accept", token=token, correlation=card["correlation_id"])
    wait_for(lambda: demo.request(card["id"]), lambda r: r["status"] == "in_progress", "початку роботи")
    card = demo.api("POST", "requests", f"/requests/{card['id']}/close", token=token, correlation=card["correlation_id"])
    assert card["status"] == "closed" and card["closed_at"]
    stock = wait_for(demo.stock, lambda m: m["on_hand"] == 18 and m["reserved"] == 0, "списання матеріалів")
    demo.record("S2", card, on_hand=stock["on_hand"], reserved=stock["reserved"])


def test_s3_shortage_compensate_replenish_and_manual(demo):
    demo.api("PUT", "resources", "/work-kits/electrical", {"items": [{"material_id": demo.material["id"], "quantity": 25}]})
    request_id = demo.create()
    card = wait_for(lambda: demo.request(request_id), lambda r: r["escalated"], "ескалації")
    assert card["status"] == "new" and card["escalation_reason"] == "insufficient_stock"
    queue = demo.api("GET", "assignment", "/queue")
    item = next(q for q in queue if q["request_id"] == request_id)
    assert item["reason"] == "insufficient_stock"
    # Майстер міг бути іншим, якщо в середовищі вже є seed-дані.
    all_masters = demo.api("GET", "resources", "/masters")
    old_bookings = []
    for master in all_masters:
        old_bookings += [b for b in demo.api("GET", "resources", f"/masters/{master['id']}/calendar?{httpx.QueryParams(demo.window)}")["bookings"] if b["request_id"] == request_id]
    assert len(old_bookings) == 1 and old_bookings[0]["status"] == "released"
    assert demo.stock()["reserved"] == 0
    demo.api("POST", "resources", f"/materials/{demo.material['id']}/receipts", {"quantity": 10})
    demo.api("POST", "assignment", f"/assignments/{item['assignment_id']}/manual", {"master_id": demo.masters[0]})
    card = demo.assigned(request_id, 2)
    assert not card["escalated"] and demo.stock()["reserved"] == 25
    assert request_id not in {q["request_id"] for q in demo.api("GET", "assignment", "/queue")}
    demo.record("S3", card, compensated=True, replenished=True, manually_issued=True)


def test_s4_reject_release_and_retry_different_master(demo):
    first = demo.assigned(demo.create())
    demo.api("POST", "assignment", f"/assignments/{first['assignment_id']}/reject", {"reason": "Не можу приїхати"},
             token=demo.master_token(first["master_id"]), correlation=first["correlation_id"])
    card = demo.assigned(first["id"], 2)
    assert card["master_id"] != first["master_id"]
    assert demo.bookings(first)[0]["status"] == "released"
    assert demo.stock()["reserved"] == 2
    demo.record("S4", card, previous_master=first["master_id"], master=card["master_id"], old_slot="released", materials_reserved=2)


def test_s5_cancel_assigned_releases_both_and_finishes_saga(demo):
    card = demo.assigned(demo.create())
    cancelled = demo.api("POST", "requests", f"/requests/{card['id']}/cancel", token=demo.client_token, correlation=card["correlation_id"])
    saga = wait_for(lambda: demo.api("GET", "assignment", "/assignments/" + card["assignment_id"]), lambda a: a["state"] == "CANCELLED", "завершення саги")
    assert demo.bookings(card)[0]["status"] == "released" and demo.stock()["reserved"] == 0
    demo.record("S5", cancelled, saga=saga["state"], slot="released", materials_reserved=0)


def test_s6_celery_timeout_compensates_and_retries(demo):
    first = demo.assigned(demo.create())
    card = demo.assigned(first['id'], 2)
    assert card['master_id'] != first['master_id']
    assert demo.bookings(first)[0]['status'] == 'released'
    assert demo.stock()['reserved'] == 2
    token = demo.master_token(card['master_id'])
    demo.api('POST', 'assignment', f"/assignments/{card['assignment_id']}/accept", token=token)
    wait_for(lambda: demo.request(card['id']), lambda r: r['status'] == 'in_progress', 'прийняття після таймауту')
    closed = demo.api('POST', 'requests', f"/requests/{card['id']}/close", token=token)
    wait_for(demo.stock, lambda m: m['reserved'] == 0 and m['on_hand'] == 18, 'списання після повторного призначення')
    demo.record('S6', closed, celery_timeout=True, previous_master=first['master_id'], compensated=True)


def test_s7_expired_candidates_escalate_to_dispatcher(demo):
    first = demo.assigned(demo.create())
    card = wait_for(lambda: demo.request(first['id']), lambda r: r['escalated'], 'ескалації після таймаутів', timeout=150)
    assert card['status'] == 'new' and card['escalation_reason'] in {'no_candidates', 'attempts_exhausted'}
    assert card['attempt'] >= 2
    wait_for(demo.stock, lambda m: m['reserved'] == 0, 'компенсацій після таймаутів')
    assert any(q['request_id'] == card['id'] for q in demo.api('GET', 'assignment', '/queue'))
    demo.record('S7', card, automatic_escalation=True, reason=card['escalation_reason'])


def test_s8_dispatcher_reassigns_unconfirmed_order(demo):
    first = demo.assigned(demo.create())
    target = next(m for m in demo.masters if m != first['master_id'])
    demo.api('POST', 'assignment', f"/assignments/{first['assignment_id']}/reassign", {'master_id': target})
    card = demo.assigned(first['id'], 2)
    assert card['master_id'] == target and demo.bookings(first)[0]['status'] == 'released'
    assert demo.stock()['reserved'] == 2
    demo.record('S8', card, dispatcher_reassign=True, previous_master=first['master_id'])


def test_s9_equal_windows_use_less_loaded_master(demo):
    first = demo.assigned(demo.create())
    second = demo.assigned(demo.create())
    assert first['master_id'] != second['master_id']
    assert first['slot']['from'] == second['slot']['from']
    demo.record('S9', second, load_aware=True, previous_master=first['master_id'])
