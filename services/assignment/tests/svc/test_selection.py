"""Проєкція майстрів і підбір кандидатів (K5)."""

import uuid

from tests.svc.helpers import CID, WINDOW


async def candidates(svc):
    return (await svc.sent("reserve.slot"))[-1]["candidates"]


async def test_request_created_starts_saga_with_candidates(svc):
    master = await svc.add_master()
    request_id = await svc.create_request()
    a = await svc.row(request_id)
    assert (a["state"], a["attempt"], a["slot_state"], a["materials_state"]) == ("PENDING", 1, "requested", "none")
    assert str(a["correlation_id"]) == CID
    [command] = await svc.sent("reserve.slot")
    assert command == {
        "assignment_id": str(a["id"]), "attempt": 1, "request_id": str(request_id),
        "candidates": [str(master)], "window": WINDOW, "duration_minutes": 120,
    }
    assert str(await svc.pool.fetchval("SELECT correlation_id FROM outbox")) == CID


async def test_only_matching_active_masters_are_candidates(svc):
    good = await svc.add_master(specializations=("electrical", "plumbing"), districts=("kyivskyi", "saltivskyi"))
    await svc.add_master(specializations=("plumbing",))
    await svc.add_master(districts=("saltivskyi",))
    await svc.add_master(active=False)
    await svc.create_request()
    assert await candidates(svc) == [str(good)]


async def test_no_candidates_goes_to_dispatcher(svc):
    request_id = await svc.create_request(urgency="urgent")
    a = await svc.row(request_id)
    assert (a["state"], a["failure_reason"], a["attempt"]) == ("FAILED", "no_candidates", 1)
    assert await svc.sent("reserve.slot") == []
    assert await svc.sent("assignment.failed") == [
        {"assignment_id": str(a["id"]), "request_id": str(request_id), "attempts": 1, "reason": "no_candidates"}
    ]
    item = await svc.pool.fetchrow("SELECT * FROM queue_item")
    assert (item["assignment_id"], item["priority"], item["reason"], item["resolved_at"]) == (
        a["id"], 1, "no_candidates", None)


async def test_less_loaded_master_goes_first(svc):
    busy = await svc.add_master()
    await svc.issued(master_id=busy)
    free = await svc.add_master()
    await svc.create_request()
    assert await candidates(svc) == [str(free), str(busy)]


async def test_at_most_ten_candidates(svc):
    for _ in range(12):
        await svc.add_master()
    await svc.create_request()
    assert len(await candidates(svc)) == 10


async def test_repeated_request_created_does_not_start_second_saga(svc):
    await svc.add_master()
    request_id = await svc.create_request()
    payload = {
        "request_id": str(request_id), "work_type": "electrical", "urgency": "normal", "district": "kyivskyi",
        "address": "вул. Сумська, 1", "description": "Не працює розетка", "preferred_window": WINDOW,
        "created_at": "2026-11-30T12:00:00Z",
    }
    assert (await svc.deliver("request.created", payload)).status_code == 200
    assert await svc.pool.fetchval("SELECT count(*) FROM assignment") == 1
    assert len(await svc.sent("reserve.slot")) == 1


async def test_invalid_request_created_is_rejected(svc):
    r = await svc.deliver("request.created", {"request_id": str(uuid.uuid4()), "work_type": "roofing"})
    assert (r.status_code, r.json()["error"]) == (422, "message_rejected")
    assert await svc.pool.fetchval("SELECT count(*) FROM assignment") == 0


async def test_window_must_end_after_it_starts(svc):
    r = await svc.deliver("request.created", {
        "request_id": str(uuid.uuid4()), "work_type": "electrical", "urgency": "normal", "district": "kyivskyi",
        "address": "a", "description": "d", "created_at": "2026-11-30T12:00:00Z",
        "preferred_window": {"from": "2026-12-01T18:00:00Z", "to": "2026-12-01T09:00:00Z"},
    })
    assert (r.status_code, r.json()["error"]) == (422, "message_rejected")


async def test_master_projection_keeps_the_newest_version(svc):
    master = await svc.add_master(version=5, full_name="Нове Ім'я")
    await svc.add_master(master_id=master, version=4, full_name="Старе Ім'я", active=False)
    row = await svc.pool.fetchrow("SELECT version, full_name, active FROM master_projection")
    assert (row["version"], row["full_name"], row["active"]) == (5, "Нове Ім'я", True)
    await svc.add_master(master_id=master, version=6, active=False)
    assert await svc.pool.fetchval("SELECT active FROM master_projection") is False
    await svc.create_request()
    assert await svc.sent("reserve.slot") == []
