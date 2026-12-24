"""HTTP API: наряди майстра, черга диспетчера, ручне призначення (K6, K7)."""

import uuid

from tests.svc.helpers import SLOT, WINDOW

# ── доступ ───────────────────────────────────────────────────────────────────


async def test_only_the_assigned_master_can_accept_or_reject(svc):
    request_id, _ = await svc.issued()
    a = await svc.row(request_id)
    stranger = uuid.uuid4()
    for action, body in (("accept", None), ("reject", {"reason": "ні"})):
        r = await svc.call("POST", f"/assignments/{a['id']}/{action}", "master", stranger, json=body)
        assert (r.status_code, r.json()["error"]) == (403, "not_your_assignment"), action
    assert (await svc.row(request_id))["state"] == "ISSUED"


async def test_accept_requires_master_role(svc):
    request_id, master = await svc.issued()
    a = await svc.row(request_id)
    for role in ("client", "dispatcher"):
        r = await svc.call("POST", f"/assignments/{a['id']}/accept", role, master)
        assert r.status_code == 403, role


async def test_accept_twice_is_a_conflict(svc):
    request_id, master = await svc.issued()
    a = await svc.row(request_id)
    await svc.call("POST", f"/assignments/{a['id']}/accept", "master", master)
    r = await svc.call("POST", f"/assignments/{a['id']}/accept", "master", master)
    assert (r.status_code, r.json()["error"]) == (409, "wrong_state")
    assert len(await svc.sent("assignment.accepted")) == 1


async def test_reject_needs_a_reason(svc):
    request_id, master = await svc.issued()
    a = await svc.row(request_id)
    r = await svc.call("POST", f"/assignments/{a['id']}/reject", "master", master, json={"reason": "  "})
    assert r.status_code == 422
    assert (await svc.row(request_id))["state"] == "ISSUED"


async def test_unknown_assignment_is_404(svc):
    r = await svc.call("POST", f"/assignments/{uuid.uuid4()}/accept", "master")
    assert (r.status_code, r.json()["error"]) == (404, "not_found")


# ── перегляд ─────────────────────────────────────────────────────────────────


async def test_master_sees_own_orders_only(svc):
    request_id, master = await svc.issued()
    await svc.issued()  # чужий наряд
    r = await svc.call("GET", "/my/assignments", "master", master)
    assert r.status_code == 200
    [order] = r.json()
    a = await svc.row(request_id)
    assert order == {
        "id": str(a["id"]), "request_id": str(request_id), "state": "ISSUED", "attempt": 1,
        "work_type": "electrical", "urgency": "normal", "district": "kyivskyi",
        "address": "вул. Сумська, 1", "description": "Не працює розетка",
        "preferred_window": WINDOW, "master_id": str(master), "slot": SLOT,
        "confirm_deadline": order["confirm_deadline"], "failure_reason": None,
    }
    assert order["confirm_deadline"].endswith("Z")
    assert (await svc.call("GET", "/my/assignments", "client", master)).status_code == 403


async def test_card_is_for_dispatcher_and_the_assigned_master(svc):
    request_id, master = await svc.issued()
    a = await svc.row(request_id)
    path = f"/assignments/{a['id']}"
    assert (await svc.call("GET", path, "dispatcher")).json()["state"] == "ISSUED"
    assert (await svc.call("GET", path, "master", master)).status_code == 200
    assert (await svc.call("GET", path, "master")).status_code == 403
    assert (await svc.call("GET", path, "client")).status_code == 403


# ── черга диспетчера й ручне призначення ─────────────────────────────────────


async def test_queue_lists_open_items_urgent_first(svc):
    normal = await svc.create_request()
    urgent = await svc.create_request(urgency="urgent", district="saltivskyi")
    r = await svc.call("GET", "/queue", "dispatcher")
    assert r.status_code == 200
    items = r.json()
    assert [i["request_id"] for i in items] == [str(urgent), str(normal)]
    assert (items[0]["reason"], items[0]["urgency"], items[0]["district"], items[0]["attempts"]) == (
        "no_candidates", "urgent", "saltivskyi", 1)
    assert items[0]["assignment_id"] == str((await svc.row(urgent))["id"])
    assert (await svc.call("GET", "/queue", "master")).status_code == 403


async def test_candidates_for_manual_choice_show_fit_and_load(svc):
    request_id = await svc.create_request()  # ще нікого немає → черга
    fits = await svc.add_master(full_name="Підходить")
    other = await svc.add_master(full_name="Інший район", districts=("saltivskyi",))
    await svc.add_master(full_name="Вимкнений", active=False)
    a = await svc.row(request_id)
    r = await svc.call("GET", f"/assignments/{a['id']}/candidates", "dispatcher")
    assert r.status_code == 200
    assert r.json() == [
        {"master_id": str(fits), "full_name": "Підходить", "phone": "+380501112233",
         "specializations": ["electrical"], "districts": ["kyivskyi"], "matches": True, "active_orders": 0},
        {"master_id": str(other), "full_name": "Інший район", "phone": "+380501112233",
         "specializations": ["electrical"], "districts": ["saltivskyi"], "matches": False, "active_orders": 0},
    ]


async def test_manual_assignment_restarts_the_saga_with_one_master(svc):
    request_id = await svc.create_request()
    master = await svc.add_master(districts=("saltivskyi",))  # не підходить за районом — рішення диспетчера
    dispatcher = uuid.uuid4()
    a = await svc.row(request_id)
    r = await svc.call("POST", f"/assignments/{a['id']}/manual", "dispatcher", dispatcher,
                       json={"master_id": str(master)})
    assert r.status_code == 200, r.text
    a = await svc.row(request_id)
    assert (a["state"], a["attempt"], a["assigned_by"], a["failure_reason"]) == ("PENDING", 2, dispatcher, None)
    command = (await svc.sent("reserve.slot"))[-1]
    assert (command["attempt"], command["candidates"]) == (2, [str(master)])
    assert await svc.pool.fetchval("SELECT resolved_at IS NOT NULL FROM queue_item") is True
    assert (await svc.call("GET", "/queue", "dispatcher")).json() == []
    # Далі — звичайна сага.
    await svc.reserve_slot(request_id, master)
    await svc.reserve_materials(request_id)
    assert (await svc.row(request_id))["state"] == "ISSUED"


async def test_manual_assignment_fails_again_returns_to_queue(svc):
    request_id = await svc.create_request()
    master = await svc.add_master()
    a = await svc.row(request_id)
    await svc.call("POST", f"/assignments/{a['id']}/manual", "dispatcher", json={"master_id": str(master)})
    a = await svc.row(request_id)
    await svc.deliver("slot.reservation_failed", {**svc.ids(a), "reason": "no_free_slot"})
    [item] = (await svc.call("GET", "/queue", "dispatcher")).json()
    assert (item["reason"], item["attempts"]) == ("no_free_slot", 2)


async def test_manual_assignment_guards(svc):
    request_id, master = await svc.issued()
    a = await svc.row(request_id)
    r = await svc.call("POST", f"/assignments/{a['id']}/manual", "dispatcher", json={"master_id": str(master)})
    assert (r.status_code, r.json()["error"]) == (409, "wrong_state")

    queued = await svc.create_request(district="slobidskyi")
    q = await svc.row(queued)
    r = await svc.call("POST", f"/assignments/{q['id']}/manual", "dispatcher", json={"master_id": str(uuid.uuid4())})
    assert (r.status_code, r.json()["error"]) == (422, "unknown_master")
    inactive = await svc.add_master(active=False)
    r = await svc.call("POST", f"/assignments/{q['id']}/manual", "dispatcher", json={"master_id": str(inactive)})
    assert (r.status_code, r.json()["error"]) == (422, "unknown_master")
    r = await svc.call("POST", f"/assignments/{q['id']}/manual", "master", json={"master_id": str(master)})
    assert r.status_code == 403


async def closed(svc, request_id, master_id):
    return await svc.deliver("request.closed", {
        "request_id": str(request_id), "master_id": str(master_id), "closed_at": SLOT["to"]})


async def test_closed_work_leaves_the_masters_list_and_load(svc):
    request_id, master = await svc.issued()
    a = await svc.row(request_id)
    await svc.call("POST", f"/assignments/{a['id']}/accept", "master", master)
    before = await svc.call("GET", f"/assignments/{a['id']}/candidates", "dispatcher")
    assert before.json()[0]["active_orders"] == 1
    for _ in range(2):  # повтор з іншим message_id нічого не міняє
        assert (await closed(svc, request_id, master)).status_code == 200
    assert (await svc.row(request_id))["state"] == "CLOSED"
    assert (await svc.call("GET", "/my/assignments", "master", master)).json() == []
    listed = (await svc.call("GET", f"/assignments/{a['id']}/candidates", "dispatcher")).json()
    assert listed[0]["active_orders"] == 0


async def test_closing_does_not_touch_unaccepted_or_unknown_work(svc):
    request_id, master = await svc.issued()
    assert (await closed(svc, request_id, master)).status_code == 200
    assert (await svc.row(request_id))["state"] == "ISSUED"
    assert (await closed(svc, uuid.uuid4(), master)).status_code == 200
    assert (await svc.deliver("request.closed", {"request_id": "x"})).status_code == 422
